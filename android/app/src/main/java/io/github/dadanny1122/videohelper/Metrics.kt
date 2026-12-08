package io.github.dadanny1122.videohelper

import android.util.Log
import org.json.JSONObject

/** 量測／紀錄：一律寫到 logcat 的 VHMetrics 標籤，給 android/tools/measure.py 用 adb 收（不寫網址、不寫標題） */
object Metrics {
    const val TAG = "VHMetrics"
    fun log(kind: String, data: JSONObject = JSONObject()) {
        data.put("kind", kind).put("t", System.currentTimeMillis()).put("engine", BuildConfig.FLAVOR)
        Log.i(TAG, data.toString())
    }
}
