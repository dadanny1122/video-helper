package io.github.dadanny1122.videohelper

import android.app.Activity
import android.app.AlertDialog
import android.app.Dialog
import android.app.KeyguardManager
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.graphics.BitmapFactory
import android.graphics.Color
import android.media.AudioAttributes
import android.media.AudioFocusRequest
import android.media.AudioManager
import android.media.MediaDataSource
import android.media.MediaPlayer
import android.os.Handler
import android.os.SystemClock
import android.view.Gravity
import android.view.KeyEvent
import android.view.SurfaceHolder
import android.view.SurfaceView
import android.view.View
import android.view.ViewGroup.LayoutParams.MATCH_PARENT
import android.view.ViewGroup.LayoutParams.WRAP_CONTENT
import android.view.WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON
import android.view.WindowManager.LayoutParams.FLAG_SECURE
import android.view.accessibility.AccessibilityManager
import android.widget.Button
import android.widget.FrameLayout
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.SeekBar
import android.widget.TextView
import org.json.JSONObject
import java.util.concurrent.Executors

/** P7-2c 電腦裡的影片：清單。打開前要過手機的螢幕鎖；離開 App 就關掉；畫面不能截圖，也不會出現在「最近使用的 App」 */
class PcShelf private constructor(private val a: Activity) {
    companion object {
        const val REQ_LOCK = 72
        private var asking: Activity? = null
        private var now: PcShelf? = null

        fun show(a: Activity) {
            val km = a.getSystemService(KeyguardManager::class.java)
            @Suppress("DEPRECATION")                        // 新的 BiometricPrompt 要多一個權限；這個是系統自己的畫面，指紋和 PIN 都可以
            val lock = if (km.isDeviceSecure) km.createConfirmDeviceCredentialIntent("電腦裡的影片", "確認是你本人") else null
            if (lock == null) { PcShelf(a).open(true); return }
            asking = a
            @Suppress("DEPRECATION")
            runCatching { a.startActivityForResult(lock, REQ_LOCK) }.onFailure { asking = null }
        }

        /** 螢幕鎖的結果（MainActivity.onActivityResult） */
        fun unlocked(a: Activity, ok: Boolean) { val mine = asking === a; asking = null; if (mine && ok) PcShelf(a).open(false) }
        /** 離開 App（切到別的 App、關螢幕）：全部關掉，回來要重新確認 */
        fun leave() { now?.close() }
        fun dp(c: Context, n: Int) = (n * c.resources.displayMetrics.density).toInt()
        /** 內容不要被狀態列、瀏海蓋住 */
        @Suppress("DEPRECATION")
        fun inset(v: View) = v.setOnApplyWindowInsetsListener { w, i -> w.setPadding(i.systemWindowInsetLeft, i.systemWindowInsetTop, i.systemWindowInsetRight, i.systemWindowInsetBottom); i }
    }

    private val main = Handler(a.mainLooper)
    private val work = Executors.newSingleThreadExecutor()          // 清單和縮圖；播放另外有自己的連線
    private var make: (() -> PcSource)? = null
    @Volatile private var line: PcSource? = null
    @Volatile private var closed = false
    private var player: PcPlayer? = null
    private var page = 0
    private lateinit var dialog: Dialog
    private lateinit var state: TextView
    private lateinit var rows: LinearLayout
    private lateinit var more: Button

    private fun dp(n: Int) = dp(a, n)

    private fun open(noLock: Boolean) {
        now?.close()
        now = this
        state = TextView(a).apply { textSize = 15f; setPadding(dp(16), dp(4), dp(16), dp(8)) }
        rows = LinearLayout(a).apply { orientation = LinearLayout.VERTICAL }
        more = Button(a).apply { isAllCaps = false; visibility = View.GONE; setOnClickListener { load() } }
        val head = LinearLayout(a).apply {
            gravity = Gravity.CENTER_VERTICAL; setPadding(dp(16), dp(8), dp(8), 0)
            addView(TextView(a).apply { text = "電腦裡的影片"; textSize = 20f }, LinearLayout.LayoutParams(0, WRAP_CONTENT, 1f))
            addView(Button(a).apply { text = "關閉"; isAllCaps = false; setOnClickListener { dialog.dismiss() } })
        }
        val list = LinearLayout(a).apply {
            orientation = LinearLayout.VERTICAL
            if (noLock) addView(TextView(a).apply { text = "⚠ 這支手機沒有設螢幕鎖，拿到手機的人都看得到這裡。"; textSize = 13f; setPadding(dp(16), 0, dp(16), dp(8)) })
            addView(state); addView(rows); addView(more)
        }
        val box = LinearLayout(a).apply {
            orientation = LinearLayout.VERTICAL
            addView(head); addView(ScrollView(a).apply { addView(list) }, LinearLayout.LayoutParams(MATCH_PARENT, 0, 1f))
        }
        inset(box)
        dialog = Dialog(a, android.R.style.Theme_DeviceDefault_NoActionBar).apply {
            window?.addFlags(FLAG_SECURE); setContentView(box); setOnDismissListener { closed() }; show()
        }
        load()
    }

    private fun close() { player?.close(); runCatching { dialog.dismiss() }; closed() }
    private fun closed() {
        if (closed) return
        closed = true
        if (now === this) now = null
        player?.close(); main.removeCallbacksAndMessages(null)
        val l = line
        work.shutdownNow()
        Thread { l?.close() }.start()                          // 關連線也算連網，不能在畫面的執行緒
    }

    /** 背景做事，結果回到畫面；關掉了就不管 */
    private fun <T> run(f: (PcSource) -> T, then: (Result<T>) -> Unit) = runCatching {
        work.execute {
            val r = runCatching {
                val m = make ?: PcHome.streams(a).also { make = it }
                f(line ?: m().also { line = it; if (closed) it.close() })
            }
            main.post { if (!closed) then(r) }
        }
    }

    private fun load() {
        state.text = if (page == 0) "讀取中…" else state.text
        more.visibility = View.GONE
        run({ PcVideos.parse(it.get("/v1/videos/${page + 1}", PcVideos.MAX_LIST)) }) { r ->
            val p = r.getOrElse {
                make = null; line?.let { l -> Thread { l.close() }.start() }; line = null      // 電腦可能換了位址：下次重新找
                state.text = "⚠ ${PcText.error(it)}"; more.text = "再試一次"; more.visibility = View.VISIBLE
                return@run
            }
            page = p.page
            p.videos.forEach(::row)
            state.text = when {
                rows.childCount > 0 -> "只能看，不能刪除或改名。影片不會存在手機裡。"
                !p.history -> "電腦設定成不保留下載紀錄，所以沒有清單可以看。"
                else -> "電腦裡還沒有下載完成的影片。"
            }
            if (p.page < p.pages) { more.text = "載入更多"; more.visibility = View.VISIBLE }
        }
    }

    private fun label(v: PcVideo, at: Int) = if (at > 0) "${v.label}・看到 ${PcVideos.clock(at * 1000)}" else v.label

    private fun row(v: PcVideo) {
        var at = v.at
        val info = TextView(a).apply { text = label(v, at); textSize = 13f; alpha = 0.7f }
        val pic = ImageView(a).apply { setBackgroundColor(0x22888888); scaleType = ImageView.ScaleType.CENTER_CROP; importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_NO }
        rows.addView(LinearLayout(a).apply {
            gravity = Gravity.CENTER_VERTICAL; setPadding(dp(16), dp(6), dp(16), dp(6)); isClickable = true; isFocusable = true
            addView(pic, LinearLayout.LayoutParams(dp(112), dp(63)))
            addView(LinearLayout(a).apply {
                orientation = LinearLayout.VERTICAL; setPadding(dp(12), 0, 0, 0)
                addView(TextView(a).apply { text = v.title; textSize = 15f; maxLines = 2; ellipsize = android.text.TextUtils.TruncateAt.END })
                addView(info)
            }, LinearLayout.LayoutParams(0, WRAP_CONTENT, 1f))
            setOnClickListener { play(v.copy(at = at)) { at = it; info.text = label(v, it) } }
        })
        thumb(v, pic, 6)
    }

    private fun thumb(v: PcVideo, pic: ImageView, left: Int) {
        run({ s -> s.get("/v1/thumb/${v.id}", PcVideos.MAX_THUMB).let { BitmapFactory.decodeByteArray(it, 0, it.size) } }) { r ->
            r.getOrNull()?.let(pic::setImageBitmap)
            if ((r.exceptionOrNull() as? PcError)?.code == "LATER" && left > 0) main.postDelayed({ if (!closed) thumb(v, pic, left - 1) }, 2000)   // 電腦還在做
        }
    }

    private fun play(v: PcVideo, saw: (Int) -> Unit) {
        val m = make ?: return
        if (player != null) return
        player = PcPlayer(a, v, m, saw) { code ->
            player = null
            if (code == null || closed) return@PcPlayer
            AlertDialog.Builder(a).setTitle("沒辦法播放").setMessage(if (code == PcPlayer.FORMAT) "這支手機播不了這部影片（格式不支援），請在電腦上看" else PcText.error(PcError(code)))
                .setPositiveButton("知道了", null).show()
            if (code == "CHANGED" || code == "GONE") { page = 0; rows.removeAllViews(); load() }
        }.also { it.show() }
    }
}

/** 播放：系統的 MediaPlayer 直接跟我們要資料，不開任何埠、不寫檔案。saw＝看到第幾秒；done＝關掉了（原因；null＝使用者自己關） */
class PcPlayer(private val a: Activity, private val v: PcVideo, source: () -> PcSource, private val saw: (Int) -> Unit, private val done: (String?) -> Unit) {
    companion object { const val FORMAT = "FORMAT"; private const val HIDE_MS = 3500L; private const val SAVE_MS = 10_000L }
    private val main = Handler(a.mainLooper)
    private val reader = PcMediaReader(v.path, v.size, source = source)
    private val mark = PcMark(v, source)
    private var saveAt = 0L
    private val player = MediaPlayer()
    private val audio = a.getSystemService(AudioManager::class.java)
    private val focus = AudioFocusRequest.Builder(AudioManager.AUDIOFOCUS_GAIN)
        .setAudioAttributes(AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_MEDIA).setContentType(AudioAttributes.CONTENT_TYPE_MOVIE).build())
        .setOnAudioFocusChangeListener({ if (it < 0) pause() }, main).build()
    /** 拔掉耳機：馬上暫停，不要變成用喇叭放出來 */
    private val noisy = object : BroadcastReceiver() { override fun onReceive(c: Context, i: Intent) = pause() }
    private val opened = now()
    private var first = 0L
    private var ready = false
    private var ended = false
    private var closed = false
    private var why: String? = null
    private var target = -1                                      // 正在拖：畫面先顯示要去的地方
    private var dragging = false
    private var lastPos = -1; private var lastMove = 0L; private var stalls = 0; private var stalled = false; private var seeks = 0
    private var hideAt = 0L

    private val view = SurfaceView(a)
    private val wait = TextView(a).apply { text = "打開中…"; setTextColor(Color.WHITE); textSize = 15f; setShadowLayer(4f, 0f, 0f, Color.BLACK) }
    private val time = TextView(a).apply { setTextColor(Color.WHITE); textSize = 13f }
    private val bar = SeekBar(a).apply { contentDescription = "播放位置"; isEnabled = false }
    private val toggle = Button(a).apply { text = "暫停"; isAllCaps = false; setOnClickListener { flip() } }
    private val resumed = LinearLayout(a)                            // 「從 12:34 接著看」＋「從頭播」
    private val panel = LinearLayout(a)
    private val box = FrameLayout(a)
    private lateinit var dialog: Dialog

    private fun now() = SystemClock.elapsedRealtime()
    private fun dp(n: Int) = PcShelf.dp(a, n)

    fun show() {
        fun button(s: String, f: () -> Unit) = Button(a).apply { text = s; isAllCaps = false; setOnClickListener { f(); stay() } }
        bar.setOnSeekBarChangeListener(object : SeekBar.OnSeekBarChangeListener {
            override fun onProgressChanged(s: SeekBar, p: Int, user: Boolean) { if (user) { time.text = label(p); if (!dragging) seek(p, false) } }
            override fun onStartTrackingTouch(s: SeekBar) { dragging = true }
            override fun onStopTrackingTouch(s: SeekBar) { dragging = false; seek(s.progress, false) }
        })
        panel.apply {
            orientation = LinearLayout.VERTICAL; setBackgroundColor(0x99000000.toInt()); isClickable = true
            addView(TextView(a).apply { text = v.title; setTextColor(Color.WHITE); textSize = 14f; maxLines = 1; ellipsize = android.text.TextUtils.TruncateAt.END; setPadding(dp(16), dp(8), dp(16), 0) })
            addView(resumed.apply {
                gravity = Gravity.CENTER_VERTICAL; setPadding(dp(16), 0, dp(12), 0); visibility = View.GONE
                addView(TextView(a).apply { text = "從 ${PcVideos.clock(v.at * 1000)} 接著看"; setTextColor(Color.WHITE); textSize = 14f }, LinearLayout.LayoutParams(0, WRAP_CONTENT, 1f))
                addView(button("從頭播") { seek(0, true); start() })
            })
            addView(bar, LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT))
            addView(LinearLayout(a).apply {
                gravity = Gravity.CENTER_VERTICAL; setPadding(dp(12), 0, dp(12), dp(8))
                addView(toggle); addView(button("退 10 秒") { jump(-10_000) }); addView(button("進 10 秒") { jump(10_000) })
                addView(View(a), LinearLayout.LayoutParams(0, 1, 1f)); addView(button("關閉") { close() })
            })
            addView(time.apply { setPadding(dp(16), 0, dp(16), dp(10)) })
        }
        box.apply {
            setBackgroundColor(Color.BLACK); contentDescription = "影片畫面，點一下顯示控制"
            addView(view, FrameLayout.LayoutParams(MATCH_PARENT, MATCH_PARENT, Gravity.CENTER))
            addView(wait, FrameLayout.LayoutParams(WRAP_CONTENT, WRAP_CONTENT, Gravity.CENTER))
            addView(panel, FrameLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT, Gravity.BOTTOM))
            setOnClickListener { if (panel.visibility == View.VISIBLE && playing()) panel.visibility = View.GONE else stay() }
            addOnLayoutChangeListener { _, l, t, r, b, ol, ot, or, ob -> if (r - l != or - ol || b - t != ob - ot) post { fit() } }      // 手機轉向
        }
        PcShelf.inset(box)
        dialog = Dialog(a, android.R.style.Theme_Black_NoTitleBar_Fullscreen).apply {
            window?.addFlags(FLAG_SECURE); setContentView(box); setOnDismissListener { close() }
            setOnKeyListener { _, k, e ->
                val mine = k == KeyEvent.KEYCODE_MEDIA_PLAY_PAUSE || k == KeyEvent.KEYCODE_SPACE || k == KeyEvent.KEYCODE_HEADSETHOOK
                if (mine && e.action == KeyEvent.ACTION_DOWN && e.repeatCount == 0) flip()
                mine
            }
            show()
        }
        a.registerReceiver(noisy, IntentFilter(AudioManager.ACTION_AUDIO_BECOMING_NOISY))
        setUp()
        stay(); main.post(tick)
    }

    private fun setUp() {
        player.setAudioAttributes(AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_MEDIA).setContentType(AudioAttributes.CONTENT_TYPE_MOVIE).build())
        player.setOnPreparedListener { if (!closed) { ready = true; bar.max = player.duration; bar.isEnabled = true; fit(); resume(); start() } }
        player.setOnInfoListener { _, what, _ -> if (what == MediaPlayer.MEDIA_INFO_VIDEO_RENDERING_START && first == 0L) { first = now() - opened; log("start") }; false }
        player.setOnVideoSizeChangedListener { _, _, _ -> fit() }
        player.setOnSeekCompleteListener { target = -1; lastPos = -1; lastMove = now() }
        player.setOnCompletionListener { ended = true; awake(false); stay(); draw(); save() }
        player.setOnErrorListener { _, _, _ -> why = reader.failure ?: FORMAT; close(); true }
        view.holder.addCallback(object : SurfaceHolder.Callback {
            private var used = false
            override fun surfaceCreated(h: SurfaceHolder) {
                if (closed) return
                player.setDisplay(h)
                if (used) return
                used = true
                Thread {                                           // 打開時可能就會來讀檔，不能在畫面的執行緒
                    runCatching {
                        player.setDataSource(object : MediaDataSource() {
                            override fun readAt(position: Long, buffer: ByteArray, offset: Int, size: Int) = reader.read(position, buffer, offset, size)
                            override fun getSize() = reader.size
                            override fun close() = reader.close()
                        })
                        player.prepareAsync()
                    }.onFailure { main.post { if (!closed) { why = reader.failure ?: FORMAT; close() } } }
                }.start()
            }
            override fun surfaceChanged(h: SurfaceHolder, f: Int, w: Int, hh: Int) {}
            override fun surfaceDestroyed(h: SurfaceHolder) { if (!closed) { runCatching { player.setDisplay(null) }; pause() } }
        })
    }

    private fun playing() = !closed && ready && player.isPlaying
    private fun awake(on: Boolean) = dialog.window?.run { if (on) addFlags(FLAG_KEEP_SCREEN_ON) else clearFlags(FLAG_KEEP_SCREEN_ON) }

    private fun start() {
        if (closed || !ready) return
        if (audio.requestAudioFocus(focus) != AudioManager.AUDIOFOCUS_REQUEST_GRANTED) { stay(); draw(); return }    // 例如正在講電話
        ended = false; player.start(); awake(true); lastPos = -1; lastMove = now(); stay(); draw()
    }
    /** 上次看到一半：從那裡開始 */
    private fun resume() {
        saveAt = now() + SAVE_MS
        if (v.at <= 0 || v.at * 1000L >= player.duration) return
        target = v.at * 1000
        player.seekTo(target.toLong(), MediaPlayer.SEEK_CLOSEST)
        resumed.visibility = View.VISIBLE
    }
    private fun pos() = if (target >= 0) target else if (ended) player.duration else player.currentPosition
    /** 告訴電腦看到哪裡；手機不存 */
    private fun save() {
        if (closed || !ready || why != null) return
        saveAt = now() + SAVE_MS
        runCatching { mark.put(pos() / 1000, player.duration / 1000)?.let(saw) }
    }
    private fun pause() { if (playing()) player.pause(); if (!closed) { awake(false); stay(); draw(); save() } }
    private fun flip() { if (playing()) pause() else start() }

    private fun seek(ms: Int, exact: Boolean) {
        if (closed || !ready) return
        target = ms.coerceIn(0, maxOf(0, player.duration - 500)); ended = false; seeks++
        resumed.visibility = View.GONE; saveAt = minOf(saveAt, now() + 2000)      // 一直拖的時候不要每一下都送
        player.seekTo(target.toLong(), if (exact) MediaPlayer.SEEK_CLOSEST else MediaPlayer.SEEK_CLOSEST_SYNC)
        stay(); draw()
    }
    private fun jump(d: Int) { if (ready && !closed) seek((if (target >= 0) target else player.currentPosition) + d, true) }

    /** 顯示控制；正在播的話過一下自己收起來（用讀螢幕功能的人不收） */
    private fun stay() { panel.visibility = View.VISIBLE; hideAt = now() + HIDE_MS }

    private fun fit() {
        val w = if (closed) 0 else player.videoWidth; val h = if (closed) 0 else player.videoHeight
        val bw = box.width - box.paddingLeft - box.paddingRight; val bh = box.height - box.paddingTop - box.paddingBottom
        if (w <= 0 || h <= 0 || bw <= 0 || bh <= 0) return
        val k = minOf(bw / w.toFloat(), bh / h.toFloat())
        view.layoutParams = FrameLayout.LayoutParams((w * k).toInt(), (h * k).toInt(), Gravity.CENTER)
    }

    private fun label(pos: Int) = "${PcVideos.clock(pos)}／${PcVideos.clock(if (ready && !closed) player.duration else 0)}"
    private fun set(t: TextView, s: String) { if (t.text.toString() != s) t.text = s }
    private fun draw() {
        if (closed) return
        set(toggle, if (playing()) "暫停" else "播放")
        if (ready && !dragging) { val p = pos(); bar.progress = p; set(time, label(p)) }
        set(wait, if (!ready) "打開中…" else "等電腦傳資料…")
        wait.visibility = if (!ready || stalled) View.VISIBLE else View.GONE
    }

    private val tick = object : Runnable {
        override fun run() {
            if (closed) return
            val t = now()
            if (ready && t >= saveAt) save()
            if (playing() && target < 0 && !ended) {
                val p = player.currentPosition
                if (p != lastPos) { lastPos = p; lastMove = t; stalled = false } else if (!stalled && t - lastMove > 700) { stalled = true; stalls++ }
            } else { lastMove = t; stalled = target >= 0 && stalled }
            if (panel.visibility == View.VISIBLE) {
                draw()
                val reads = a.getSystemService(AccessibilityManager::class.java).isTouchExplorationEnabled
                if (playing() && !dragging && !reads && t > hideAt) panel.visibility = View.GONE
            } else if ((wait.visibility == View.VISIBLE) != (!ready || stalled)) draw()
            main.postDelayed(this, 250)
        }
    }

    private fun log(k: String) = Metrics.log("pc-watch", JSONObject().put("what", k).put("ms", first).put("sec", if (ready) runCatching { player.duration / 1000 }.getOrDefault(0) else 0)
        .put("w", runCatching { player.videoWidth }.getOrDefault(0)).put("stalls", stalls).put("seeks", seeks).put("from", v.at).put("why", why ?: ""))

    fun close() {
        if (closed) return
        log("close"); save()
        closed = true; ready = false
        mark.close()
        main.removeCallbacksAndMessages(null)
        audio.abandonAudioFocusRequest(focus)
        runCatching { a.unregisterReceiver(noisy) }
        runCatching { dialog.dismiss() }
        // 先關讀檔（可能正在等 Wi-Fi），再放掉播放器；都不在畫面的執行緒做，不然會卡住
        Thread { runCatching { reader.close() }; runCatching { player.release() } }.start()
        done(why)
    }
}
