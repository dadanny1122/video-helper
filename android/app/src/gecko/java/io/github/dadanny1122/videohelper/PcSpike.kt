package io.github.dadanny1122.videohelper

import android.app.Activity
import android.app.AlertDialog
import android.app.Dialog
import android.media.MediaDataSource
import android.media.MediaPlayer
import android.os.Handler
import android.os.SystemClock
import android.view.Gravity
import android.view.SurfaceHolder
import android.view.SurfaceView
import android.view.View
import android.view.ViewGroup.LayoutParams.MATCH_PARENT
import android.view.ViewGroup.LayoutParams.WRAP_CONTENT
import android.view.WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON
import android.view.WindowManager.LayoutParams.FLAG_SECURE
import android.widget.Button
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.SeekBar
import android.widget.TextView
import org.json.JSONArray
import org.json.JSONObject

/** P7-2a 驗證用（不合併）：系統的 MediaPlayer 直接播電腦裡的影片，量開始、拖進度、停頓。不記片名 */
class PcSpike(private val a: Activity) {
    private val main = Handler(a.mainLooper)
    private val stats = PcStream.Stats()
    private var player: MediaPlayer? = null
    private var reader: PcMediaReader? = null
    private var ready = false
    private var seeking = 0L                       // 開始拖的時間；0＝沒有在拖
    private var seekFrom = -1                      // 拖完的位置；播過它 200 毫秒才算「接著播了」
    private var auto = -1
    private val seeks = ArrayList<Long>()
    private var lastPos = -1; private var lastMove = 0L; private var stalled = false
    private var stalls = 0; private var stallMs = 0L; private var stallMax = 0L; private var played = 0L; private var lastTick = 0L; private var lastLog = 0L
    private var opened = 0L
    private var number = 0
    private var ended = false
    private lateinit var info: TextView
    private lateinit var bar: SeekBar
    private lateinit var dialog: Dialog

    private fun now() = SystemClock.elapsedRealtime()
    private fun dp(n: Int) = (n * a.resources.displayMetrics.density).toInt()

    fun pick() = PcHome.io.execute {
        val r = runCatching {
            val open = PcHome.stream(a, stats)
            val l = open().use { JSONObject(String(it.get("/v1/spike/videos", 256 * 1024), Charsets.UTF_8)).getJSONArray("videos") }
            open to (0 until l.length()).map { l.getJSONObject(it) }
        }
        a.runOnUiThread {
            if (a.isFinishing || a.isDestroyed) return@runOnUiThread
            val (open, l) = r.getOrElse {
                AlertDialog.Builder(a).setTitle("播放測試").setMessage(if ((it as? PcError)?.code == "NOT_FOUND") "電腦不是播放測試版，或沒有設定測試資料夾" else PcText.error(it)).setPositiveButton("知道了", null).show()
                return@runOnUiThread
            }
            AlertDialog.Builder(a).setTitle(if (l.isEmpty()) "測試資料夾裡沒有 MP4" else "選一部")
                .setItems(l.map { "${it.getString("name")}（${it.getLong("size") / 1_000_000} MB）" }.toTypedArray()) { _, i -> play(open, l[i]) }
                .setNegativeButton("關閉", null).show()
        }
    }

    private fun play(open: () -> PcStream, v: JSONObject) {
        number = v.getInt("n")
        opened = now()
        val rd = PcMediaReader("/v1/spike/media/$number", v.getLong("size"), stream = open).also { it.took = stats::block; reader = it }
        val view = SurfaceView(a)
        val box = FrameLayout(a).apply { setBackgroundColor(android.graphics.Color.BLACK); addView(view, FrameLayout.LayoutParams(MATCH_PARENT, MATCH_PARENT, Gravity.CENTER)) }
        info = TextView(a).apply { setTextColor(android.graphics.Color.WHITE); textSize = 13f; text = "打開中…"; importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_NO }   // 一直在變：不然 CI 的自動點擊等不到畫面靜止
        bar = SeekBar(a).apply {
            importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_NO
            setOnSeekBarChangeListener(object : SeekBar.OnSeekBarChangeListener {
                override fun onProgressChanged(s: SeekBar, p: Int, user: Boolean) {}
                override fun onStartTrackingTouch(s: SeekBar) {}
                override fun onStopTrackingTouch(s: SeekBar) = seek(s.progress)
            })
        }
        val buttons = LinearLayout(a).apply {
            addView(Button(a).apply { text = "播放／暫停"; setOnClickListener { player?.takeIf { ready }?.let { if (it.isPlaying) it.pause() else { ended = false; it.start() }; reset() } } })
            addView(Button(a).apply { text = "自動拖 20 次"; setOnClickListener { if (ready && auto < 0) { seeks.clear(); auto = 0; next() } } })
            addView(Button(a).apply { text = "關閉"; setOnClickListener { dialog.dismiss() } })
        }
        box.addView(LinearLayout(a).apply {
            orientation = LinearLayout.VERTICAL; setPadding(dp(16), dp(8), dp(16), dp(32)); setBackgroundColor(0x99000000.toInt())
            addView(info); addView(bar, LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT)); addView(buttons)
        }, FrameLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT, Gravity.BOTTOM))
        dialog = Dialog(a, android.R.style.Theme_Black_NoTitleBar_Fullscreen).apply {
            setContentView(box); window?.addFlags(FLAG_SECURE or FLAG_KEEP_SCREEN_ON); setOnDismissListener { stop() }; show()
        }
        val p = MediaPlayer().also { player = it }
        p.setOnPreparedListener {
            ready = true; bar.max = p.duration; p.start(); reset()
            log("prepared", JSONObject().put("ms", now() - opened).put("sec", p.duration / 1000).put("w", p.videoWidth).put("h", p.videoHeight).put("bytes", v.getLong("size")))
        }
        p.setOnInfoListener { _, what, _ -> if (what == MediaPlayer.MEDIA_INFO_VIDEO_RENDERING_START) log("first-frame", JSONObject().put("ms", now() - opened)); false }
        p.setOnVideoSizeChangedListener { _, w, h ->
            if (w > 0 && h > 0 && box.width > 0) {
                val k = minOf(box.width / w.toFloat(), box.height / h.toFloat())
                view.layoutParams = FrameLayout.LayoutParams((w * k).toInt(), (h * k).toInt(), Gravity.CENTER)
            }
        }
        p.setOnSeekCompleteListener { if (seeking > 0) seekFrom = p.currentPosition }
        p.setOnCompletionListener { ended = true; summary("completed") }
        p.setOnErrorListener { _, what, extra -> ready = false; info.text = "播不了（$what／$extra）"; log("error", JSONObject().put("what", what).put("extra", extra)); summary("error"); true }
        view.holder.addCallback(object : SurfaceHolder.Callback {
            private var first = true
            override fun surfaceCreated(h: SurfaceHolder) {
                if (player !== p) return
                p.setDisplay(h)
                if (!first) return
                first = false
                PcHome.io.execute { runCatching {                    // 打開時可能就會來讀檔，不能在畫面的執行緒
                    p.setDataSource(object : MediaDataSource() {
                        override fun readAt(position: Long, buffer: ByteArray, offset: Int, size: Int) = rd.read(position, buffer, offset, size)
                        override fun getSize() = rd.size
                        override fun close() = rd.close()
                    })
                    p.prepareAsync()
                }.onFailure { e -> a.runOnUiThread { info.text = "打不開：${e.javaClass.simpleName}" }; log("error", JSONObject().put("open", e.javaClass.simpleName)) } }
            }
            override fun surfaceChanged(h: SurfaceHolder, f: Int, w: Int, hh: Int) {}
            override fun surfaceDestroyed(h: SurfaceHolder) { if (player === p) runCatching { p.setDisplay(null); if (ready && p.isPlaying) p.pause() } }
        })
        lastLog = now()
        main.post(tick)
    }

    private fun reset() { lastPos = -1; lastMove = now(); stalled = false }

    private fun seek(ms: Int) {
        val p = player?.takeIf { ready } ?: return
        seeking = now(); seekFrom = -1; ended = false
        p.seekTo(ms.toLong(), MediaPlayer.SEEK_CLOSEST_SYNC)
        if (!p.isPlaying) p.start()
    }

    /** 位置固定（不是亂數），每次測的都一樣；前後跳著來，快取幫不上忙 */
    private fun next() {
        val p = player?.takeIf { ready } ?: return
        if (auto >= 20) {
            val s = seeks.sorted()
            log("seeks", JSONObject().put("n", s.size).put("ok", s.count { it < 10_000 }).put("mid", s[s.size / 2]).put("max", s.last()).put("all", JSONArray(seeks as Collection<*>)))
            auto = -1; return
        }
        auto++
        seek((p.duration * (0.03 + 0.9 * ((auto * 7) % 20) / 20.0)).toInt())
    }

    private val tick = object : Runnable {
        override fun run() {
            val p = player ?: return
            val t = now()
            if (ready) runCatching {
                val pos = p.currentPosition
                if (seeking > 0) {
                    val ok = seekFrom >= 0 && pos >= seekFrom + 200
                    if (ok || t - seeking > 10_000) {
                        val ms = t - seeking
                        seeking = 0; reset()
                        if (auto >= 0) { seeks.add(if (ok) ms else 10_000L); main.postDelayed({ next() }, 700) } else log("seek", JSONObject().put("ms", ms).put("ok", ok))
                    }
                } else if (p.isPlaying && !ended) {
                    if (pos != lastPos) {
                        if (stalled) { val d = t - lastMove; stallMs += d; stallMax = maxOf(stallMax, d); stalled = false; log("stall", JSONObject().put("ms", d).put("at", pos / 1000)) }
                        if (lastTick > 0) played += t - lastTick
                        lastPos = pos; lastMove = t
                    } else if (!stalled && t - lastMove > 700) { stalled = true; stalls++ }
                }
                bar.progress = if (seeking > 0) bar.progress else pos
                info.text = "${pos / 1000}／${p.duration / 1000} 秒｜停頓 $stalls 次" + (if (stalled) "（等資料中）" else "") + (if (auto >= 0) "｜拖進度 $auto／20" else "") +
                    (if (auto < 0 && seeks.size == 20) "｜拖進度中位 ${seeks.sorted()[10]} 毫秒、最慢 ${seeks.max()} 毫秒" else "")
                if (t - lastLog > 60_000) { lastLog = t; summary("minute") }
            }
            lastTick = t
            main.postDelayed(this, 100)
        }
    }

    private fun log(k: String, d: JSONObject) = Metrics.log("spike-$k", d.put("file", number))
    private fun summary(why: String) = log("play", JSONObject(stats.summary()).put("why", why).put("playedSec", played / 1000).put("stalls", stalls).put("stallMs", stallMs).put("stallMax", stallMax))

    /** 先關掉讀檔（可能正在等 Wi-Fi），再放掉播放器；都不在畫面的執行緒做，不然會卡住 */
    private fun stop() {
        main.removeCallbacks(tick)
        summary("closed")
        val p = player; val r = reader
        player = null; ready = false
        PcHome.io.execute { runCatching { r?.close() }; runCatching { p?.release() } }
    }
}
