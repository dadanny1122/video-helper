package io.github.dadanny1122.videohelper

import org.json.JSONObject

/**
 * 內建擴充登記表（docs/mobile/03 §2.3）：每個自有擴充各自一張「原生指令白名單」，
 * A 擴充不能叫 B 擴充的指令；沒登記的擴充（包含從 AMO 裝的）一律叫不到原生。
 */
object BuiltIns {
    data class Ext(
        val id: String,
        val uri: String,
        val actions: Set<String>,
        /** 使用者可以從選單開關（P2 期間預設關，避免跟暴力猴同時跑兩份腳本） */
        val userToggle: Boolean,
    )

    val VIDEO_HELPER = Ext("video-helper@app", "resource://android/assets/videohelper/", setOf("ext.ready"), userToggle = true)
    val PROBE = Ext(MainActivity.PROBE_ID, MainActivity.PROBE_URI, setOf("ping", "download.start"), userToggle = false)
    val ALL = listOf(VIDEO_HELPER, PROBE)

    fun byId(id: String): Ext? = ALL.firstOrNull { it.id == id }
}

/** video-helper@app 的 background 註冊好內容腳本後回報（docs/mobile/05 D1：App 等它才開第一頁） */
object VhReady {
    @Volatile var at = 0L
        private set
    @Volatile var info: JSONObject? = null
        private set

    fun mark(m: JSONObject) {
        info = JSONObject().put("ok", m.optBoolean("ok")).put("version", m.optString("version").take(40))
            .put("matches", m.optInt("matches")).put("ms", m.optLong("ms"))
            .put("error", if (m.isNull("error")) "" else m.optString("error").take(200))   // 沒錯誤時是 JSON null，不要顯示成「null」
        at = System.currentTimeMillis()
    }

    fun reset() { at = 0L }
}
