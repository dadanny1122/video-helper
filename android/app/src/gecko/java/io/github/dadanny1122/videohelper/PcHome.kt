package io.github.dadanny1122.videohelper

import android.app.Activity
import android.app.AlertDialog
import android.content.Context
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.text.InputType
import android.view.Gravity
import android.view.View
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ProgressBar
import android.widget.ScrollView
import android.widget.TextView
import android.widget.Toast
import org.json.JSONObject
import java.net.Inet4Address
import java.net.InetAddress
import java.net.NetworkInterface
import java.security.KeyPairGenerator
import java.security.KeyStore
import java.security.PrivateKey
import java.security.Signature
import java.security.spec.ECGenParameterSpec
import java.util.concurrent.Executors
import java.util.concurrent.atomic.AtomicBoolean

/** 手機的金鑰放在 Android Keystore：App 只能請它簽章，拿不到私鑰。每次配對都做新的，取消配對就刪掉 */
private class KeystoreKey(override val spki: ByteArray, private val key: PrivateKey) : PcKey {
    override fun sign(data: ByteArray): ByteArray = Signature.getInstance("SHA256withECDSA").run { initSign(key); update(data); sign() }

    companion object {
        private const val ALIAS = "vh-pc-link"
        private fun store() = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
        fun load(): PcKey? = runCatching {
            val s = store()
            KeystoreKey(s.getCertificate(ALIAS).publicKey.encoded, s.getKey(ALIAS, null) as PrivateKey)
        }.getOrNull()
        fun fresh(): PcKey {
            delete()
            KeyPairGenerator.getInstance(KeyProperties.KEY_ALGORITHM_EC, "AndroidKeyStore").apply {
                initialize(KeyGenParameterSpec.Builder(ALIAS, KeyProperties.PURPOSE_SIGN)
                    .setAlgorithmParameterSpec(ECGenParameterSpec("secp256r1")).setDigests(KeyProperties.DIGEST_SHA256).build())
            }.generateKeyPair()
            return load() ?: throw PcError("KEYSTORE")
        }
        fun delete() { runCatching { store().deleteEntry(ALIAS) } }
    }
}

/** P7-1b 家裡的電腦：配對資料、送影片。會連網的都不能在畫面的執行緒呼叫 */
object PcHome {
    private const val PREFS = "vhpc"          // 只有電腦的指紋、位址、名稱（App 不給備份）；私鑰在 Keystore
    private val http = PcHttp()
    private val finder = PcFinder()
    val io = Executors.newFixedThreadPool(2)
    @Volatile private var client: PcClient? = null

    private fun prefs(c: Context) = c.applicationContext.getSharedPreferences(PREFS, Context.MODE_PRIVATE)

    fun paired(c: Context): PcInfo? = runCatching {
        JSONObject(prefs(c).getString("pc", null) ?: return null).let { PcInfo(it.getString("pin"), it.getString("host"), it.getInt("port"), it.getString("name")) }
    }.getOrNull()

    private fun save(c: Context, i: PcInfo) = prefs(c).edit().putString("pc", JSONObject().put("pin", i.pin).put("host", i.host).put("port", i.port).put("name", i.name).toString()).apply()

    fun client(c: Context): PcClient {
        client?.let { return it }
        val i = paired(c) ?: throw PcError("NOT_PAIRED")
        val k = KeystoreKey.load() ?: throw PcError("NOT_PAIRED")
        return PcClient(http, k, i, { finder.find(it, targets()).firstOrNull() }, { save(c, it) }).also { client = it }
    }

    /** 看電腦裡的影片用的連線（要幾條開幾條）。先問一次電腦：換了位址的話，這一步會找到新的 */
    fun streams(c: Context): () -> PcSource {
        client(c).call("GET", "/v1/info")
        val k = KeystoreKey.load() ?: throw PcError("NOT_PAIRED")
        val i = paired(c) ?: throw PcError("NOT_PAIRED")
        return { PcStream(i, k) }
    }

    /** 家裡網路的廣播位址 */
    private fun targets(): List<InetAddress> = runCatching {
        NetworkInterface.getNetworkInterfaces().toList().filter { it.isUp && !it.isLoopback }.flatMap { it.interfaceAddresses }
            .filter { a -> (a.address as? Inet4Address)?.hostAddress?.let(PcProto::isLan) == true }.mapNotNull { it.broadcast }
    }.getOrDefault(emptyList()).distinct()

    fun search(): List<PcFinder.Found> = finder.find(null, targets())
    fun pairing(host: String, port: Int) = PcPairing(http, KeystoreKey.fresh(), host, port)
    fun accept(c: Context, i: PcInfo) { client = null; save(c, i) }

    /** 手機這邊一定會忘掉；電腦連得到的話也請它刪 */
    fun forget(c: Context, info: PcInfo? = paired(c)) {
        runCatching { KeystoreKey.load()?.let { k -> info?.let { PcClient(http, k, it).call("POST", "/v1/unpair", JSONObject()) } } }
        client = null
        KeystoreKey.delete()
        prefs(c).edit().clear().apply()
    }

    /** 把影片交給電腦；media＝影片真正的位址（沒有就讓電腦自己讀網頁）。結果用提示顯示，回呼在畫面的執行緒 */
    fun send(a: Activity, pageUrl: String, media: String?, height: Int?, title: String?, done: (Boolean) -> Unit = {}) {
        val id = PcProto.randomHex()
        val name = paired(a)?.name ?: "電腦"
        Toast.makeText(a, "交給「$name」中…", Toast.LENGTH_SHORT).show()
        io.execute {
            val e = runCatching { client(a).send(id, pageUrl, media, height, title) }.exceptionOrNull()
            NativeBridge.log.add("", "pc.send", e == null, if (e == null) "電腦收到了" else (e as? PcError)?.code ?: e.javaClass.simpleName, UrlGuard.hostOf(pageUrl))
            Metrics.log("pc-send", JSONObject().put("ok", e == null).put("code", (e as? PcError)?.code ?: ""))
            a.runOnUiThread {
                if (a.isFinishing || a.isDestroyed) return@runOnUiThread
                if (e == null) Toast.makeText(a, "✅ 已交給「$name」下載，進度看 ⋮ →「家裡的電腦…」", Toast.LENGTH_LONG).show()
                else AlertDialog.Builder(a).setTitle("沒有送到電腦").setMessage(PcText.error(e)).setPositiveButton("知道了", null).show()
                done(e == null)
            }
        }
    }
}

/** ⋮ →「家裡的電腦…」：配對、送這一頁、看進度。打開時每 2 秒問一次電腦 */
class PcScreen(private val a: Activity, private val page: () -> String?) {
    private val box = LinearLayout(a).apply { orientation = LinearLayout.VERTICAL; setPadding(dp(20), dp(8), dp(20), dp(8)) }
    private lateinit var dialog: AlertDialog
    private val busy = AtomicBoolean(false)
    private var state: TextView? = null
    private var jobs: LinearLayout? = null
    private var shape: List<String> = emptyList()
    private var rows: List<Triple<TextView, TextView, ProgressBar>> = emptyList()     // 片名、狀態、進度條
    private var pairing: PcPairing? = null
    private var watch: Button? = null                       // 電腦版夠新才顯示
    private var asked = false
    private val main = android.os.Handler(a.mainLooper)
    private val tick = object : Runnable { override fun run() { refresh(); main.postDelayed(this, 2000) } }

    private fun dp(n: Int) = (n * a.resources.displayMetrics.density).toInt()
    private fun text(s: String, size: Float = 15f) = TextView(a).apply { text = s; textSize = size; setPadding(0, dp(8), 0, dp(4)); box.addView(this) }
    private fun button(s: String, f: () -> Unit) = Button(a).apply { text = s; isAllCaps = false; setOnClickListener { f() }; box.addView(this) }
    private fun open() = dialog.isShowing && !a.isFinishing && !a.isDestroyed

    /** 背景做事，結果回到畫面；畫面關了就不管 */
    private fun <T> work(f: () -> T, then: (Result<T>) -> Unit) = PcHome.io.execute { val r = runCatching(f); a.runOnUiThread { if (open()) then(r) } }

    fun show() {
        dialog = AlertDialog.Builder(a).setTitle("家裡的電腦").setView(ScrollView(a).apply { addView(box) }).setPositiveButton("關閉", null)
            .setOnDismissListener { main.removeCallbacks(tick); if (pairing != null && PcHome.paired(a) == null) PcHome.io.execute { PcHome.forget(a, null) } }
            .show()
        draw()
    }

    private fun draw() {
        main.removeCallbacks(tick)
        box.removeAllViews(); state = null; jobs = null; shape = emptyList(); rows = emptyList(); pairing = null; watch = null; asked = false
        val pc = PcHome.paired(a)
        if (pc == null) drawNew() else drawPaired(pc)
    }

    // ---------- 還沒配對 ----------
    private fun drawNew(error: String? = null) {
        box.removeAllViews()
        error?.let { text("❌ $it") }
        text("手機看到影片，交給家裡的電腦下載：手機不佔空間、不耗電。\n\n1. 電腦版（v1.55.0 以上）打開「設定」→「手機連動」→「配對手機」\n2. 手機和電腦連同一個 Wi-Fi\n3. 按下面的「配對」")
        button("配對") { search() }
        button("自己輸入電腦位址") { askAddress() }
    }

    private fun search() {
        box.removeAllViews(); text("找電腦中…")
        work({ PcHome.search() }) { r ->
            val l = r.getOrDefault(emptyList())
            when (l.size) {
                0 -> drawNew("找不到電腦。請先在電腦按「配對手機」，並確認連同一個 Wi-Fi（訪客 Wi-Fi 通常不行）。還是找不到，就用「自己輸入電腦位址」，位址寫在電腦的配對畫面上")
                1 -> pair(l[0].host, l[0].port)
                else -> { box.removeAllViews(); text("找到 ${l.size} 台，選你的電腦："); l.forEach { f -> button("${f.name}（${f.host}）") { pair(f.host, f.port) } } }
            }
        }
    }

    private fun askAddress() {
        val e = EditText(a).apply { hint = "例：192.168.1.5"; inputType = InputType.TYPE_CLASS_PHONE; setSingleLine(); filters = arrayOf(android.text.InputFilter.LengthFilter(64)) }
        AlertDialog.Builder(a).setTitle("電腦的位址").setMessage("寫在電腦的配對畫面上").setView(e)
            .setPositiveButton("連線") { _, _ ->
                val p = PcProto.address(e.text.toString())
                if (p == null) drawNew(PcText.error(PcError("BAD_ADDRESS"))) else pair(p.first, p.second)
            }.setNegativeButton("取消", null).show()
    }

    private fun pair(host: String, port: Int) {
        box.removeAllViews(); text("連線中…")
        val phone = android.os.Build.MODEL
        work({ PcHome.pairing(host, port).let { it to it.start(phone) } }) { r ->
            val (p, code) = r.getOrElse { drawNew(PcText.error(it)); return@work }
            pairing = p
            box.removeAllViews()
            text("在電腦「${p.pcName}」輸入這個號碼：")
            text("${code.take(3)} ${code.drop(3)}", 40f).apply { gravity = Gravity.CENTER; typeface = android.graphics.Typeface.MONOSPACE; contentDescription = code }
            state = text("等你在電腦輸入…")
            wait(p, 0)
        }
    }

    private fun wait(p: PcPairing, misses: Int) {
        if (pairing !== p || !open()) return
        work({ Thread.sleep(1000); p.state() }) { r ->
            if (pairing !== p) return@work
            val s = r.getOrNull()
            when {
                s == "approved" -> confirm(p)
                s == "waiting" -> wait(p, 0)
                s == null && misses < 5 -> wait(p, misses + 1)       // Wi-Fi 斷一下
                else -> { pairing = null; PcHome.io.execute { PcHome.forget(a, null) }; drawNew(if (s == null) PcText.error(r.exceptionOrNull()!!) else "沒有配對成功：電腦那邊時間到了，或號碼輸入錯太多次") }
            }
        }
    }

    /** 不能省：中間人可以騙手機說「成功了」，只有使用者看得到電腦真正的畫面 */
    private fun confirm(p: PcPairing) {
        AlertDialog.Builder(a).setTitle("電腦有沒有顯示「配對完成」？").setCancelable(false)
            .setMessage("看一下電腦的畫面。\n\n有顯示才按「有」。沒有的話按「沒有」：可能有人在同一個 Wi-Fi 冒充你的電腦。")
            .setPositiveButton("有") { _, _ -> PcHome.accept(a, p.info()); NativeBridge.note("已配對家裡的電腦"); if (open()) draw() }
            .setNegativeButton("沒有") { _, _ -> pairing = null; PcHome.io.execute { PcHome.forget(a, p.info()) }; if (open()) drawNew("沒有配對。請確認電腦是你自己的，再試一次") }.showGuarded()
    }

    // ---------- 配對好了 ----------
    private fun drawPaired(pc: PcInfo) {
        text("電腦：${pc.name}", 17f)
        state = text("連線中…")
        val url = page()
        if (url != null && UrlGuard.check(url, NativeBridge.sites(a)) == null) {
            button("把這一頁送到電腦") { PcHome.send(a, url, null, null, null) { if (open()) refresh() } }
            text("在影片頁按 ⬇ 選畫質，再按「送到電腦」會更準（有些網站不讓電腦自己讀網頁）。", 13f)
        } else text("在影片頁按 ⬇ 選畫質，再按「送到電腦」。", 13f)
        watch = button("看電腦裡的影片") { PcShelf.show(a) }.apply { visibility = View.GONE }
        text("送過去的影片", 17f)
        jobs = LinearLayout(a).apply { orientation = LinearLayout.VERTICAL; box.addView(this) }
        button("取消配對") {
            AlertDialog.Builder(a).setMessage("取消和「${pc.name}」的配對？已經交給電腦的影片會繼續下載。")
                .setPositiveButton("取消配對") { _, _ -> work({ PcHome.forget(a) }) { draw() } }.setNegativeButton("不要", null).show()
        }
        tick.run()
    }

    private fun refresh() {
        if (!busy.compareAndSet(false, true)) return
        PcHome.io.execute {
            val r = runCatching { PcHome.client(a).call("GET", "/v1/jobs").getJSONArray("jobs").let { l -> (0 until l.length()).map { l.getJSONObject(it) } } }
            busy.set(false)
            a.runOnUiThread { if (open()) fill(r) }
        }
    }

    private fun fill(r: Result<List<JSONObject>>) {
        val box = jobs ?: return
        val list = r.getOrElse { state?.text = "⚠ ${PcText.error(it)}"; return }
        state?.text = "✅ 連得到"
        if (!asked) {
            asked = true
            work({ PcHome.client(a).call("GET", "/v1/info").optJSONArray("features")?.let { f -> (0 until f.length()).any { f.optString(it) == "watch" } } == true }) { r ->
                if (r.isFailure) asked = false else if (r.getOrDefault(false)) watch?.visibility = View.VISIBLE
            }
        }
        val ids = list.map { it.optString("ticket") }
        if (ids != shape || box.childCount == 0) {
            shape = ids
            box.removeAllViews()
            if (list.isEmpty()) box.addView(TextView(a).apply { text = "（還沒有）" })
            rows = list.map {
                val n = TextView(a).apply { textSize = 15f; maxLines = 2; setPadding(0, dp(10), 0, 0) }
                box.addView(n)
                val t = TextView(a); val b = ProgressBar(a, null, android.R.attr.progressBarStyleHorizontal).apply { max = 1000 }
                box.addView(t); box.addView(b); Triple(n, t, b)
            }
        }
        list.zip(rows).forEach { (j, v) ->
            val (s, bar) = PcText.row(j.optString("status"), j.optDouble("progress", 0.0), j.optString("error"))
            val name = PcText.title(j.optString("title"))                 // 電腦讀完網頁才知道片名，所以每次都要看
            if (v.first.text.toString() != name) v.first.text = name
            if (v.second.text.toString() != s) v.second.text = s
            v.third.visibility = if (bar == null) View.GONE else View.VISIBLE
            bar?.let { v.third.progress = it }
        }
    }
}
