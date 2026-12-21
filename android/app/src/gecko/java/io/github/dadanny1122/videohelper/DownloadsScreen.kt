package io.github.dadanny1122.videohelper

import android.app.Activity
import android.app.AlertDialog
import android.content.Intent
import android.net.Uri
import android.os.Handler
import android.os.Looper
import android.view.View
import android.widget.Button
import android.widget.LinearLayout
import android.widget.ProgressBar
import android.widget.ScrollView
import android.widget.TextView
import android.widget.Toast
import java.util.concurrent.Executors

/** 下載清單（P3-5a）：⋮ →「下載清單…」。打開時每 2 秒更新一次；讀寫資料庫都在背景執行緒 */
class DownloadsScreen(private val a: Activity, private val openPage: (String) -> Unit) {
    private class RowView(val shape: List<Any>, val status: TextView, val bar: ProgressBar)

    private val io = Executors.newSingleThreadExecutor()
    private val main = Handler(Looper.getMainLooper())
    private val box = LinearLayout(a).apply { orientation = LinearLayout.VERTICAL; setPadding(dp(20), dp(8), dp(20), dp(8)) }
    private var rows: List<RowView> = emptyList()
    private var dialog: AlertDialog? = null
    private val tick = object : Runnable { override fun run() { refresh(); main.postDelayed(this, 2000) } }

    private fun dp(n: Int) = (n * a.resources.displayMetrics.density).toInt()
    private fun toast(s: String) = a.runOnUiThread { Toast.makeText(a, s, Toast.LENGTH_LONG).show() }

    fun show() {
        dialog = AlertDialog.Builder(a).setTitle("下載清單").setView(ScrollView(a).apply { addView(box) })
            .setPositiveButton("關閉", null)
            .setNeutralButton("清除已完成", null)
            .setOnDismissListener { main.removeCallbacks(tick); io.shutdown() }
            .show().also { d ->
                // 另外設定，按了才不會關掉清單
                d.getButton(AlertDialog.BUTTON_NEUTRAL).setOnClickListener {
                    AlertDialog.Builder(a).setMessage("把「完成」的紀錄都從清單拿掉？\n已存好的影片不會刪掉。")
                        .setPositiveButton("全部清除") { _, _ ->
                            note("清除已完成")
                            work { st -> st.all().filter { it.state == JobState.DONE }.forEach { st.cancel(it.id) } }
                        }.setNegativeButton("不要", null).show()
                }
            }
        tick.run()
    }

    /**
     * 按了哪個按鈕寫進原生紀錄（實機測到「列不見了卻查不出原因」）。只記按鈕和工作編號前 8 碼，不記檔名、網址。
     * 也寫一行 Metrics 給模擬器測試核對
     */
    private fun note(what: String, id: String? = null) {
        NativeBridge.log.add("", "download.list", null, "按「$what」" + (id?.let { "｜${it.take(8)}" } ?: ""))
        Metrics.log("list-act", org.json.JSONObject().put("act", what))
    }

    /** 在背景做一件事，做完更新畫面 */
    private fun work(f: (DownloadStore) -> Unit) {
        if (io.isShutdown) return
        io.execute {
            runCatching { Downloads.get(a); f(DownloadStore.get(a)) }.onFailure { toast("下載清單出錯：${it.javaClass.simpleName}") }
            val list = runCatching { DownloadRow.list(DownloadStore.get(a).all()) }.getOrDefault(emptyList())
            main.post { draw(list) }
        }
    }

    private fun refresh() = work {}

    private fun draw(list: List<DownloadRow>) {
        if (dialog?.isShowing != true) return
        // 列和按鈕沒變就只改文字和進度，不重畫（不然正在按的按鈕會不見）
        val shapes = list.map { listOf(it.id, it.actions) }
        if (rows.map { it.shape } != shapes || box.childCount == 0) {
            box.removeAllViews()
            if (list.isEmpty()) box.addView(TextView(a).apply { text = "沒有下載。紀錄保留 7 天；清除紀錄不會刪掉已存好的影片。" })
            rows = list.map(::build)
        }
        list.zip(rows).forEach { (r, v) ->
            if (v.status.text.toString() != r.status) v.status.text = r.status
            v.bar.visibility = if (r.progress == null) View.GONE else View.VISIBLE
            r.progress?.let { v.bar.progress = it }
        }
    }

    private fun build(r: DownloadRow): RowView {
        val status = TextView(a)
        val bar = ProgressBar(a, null, android.R.attr.progressBarStyleHorizontal).apply { max = 1000 }
        box.addView(TextView(a).apply { text = DownloadRow.shortName(r.name); textSize = 16f; maxLines = 2; setPadding(0, dp(12), 0, 0); setOnClickListener { details(r.id) } })
        box.addView(status)
        box.addView(bar)
        box.addView(LinearLayout(a).apply {
            r.actions.forEach { act -> addView(Button(a, null, android.R.attr.borderlessButtonStyle).apply { text = act.label; setOnClickListener { act(r, act) } }) }
        })
        return RowView(listOf(r.id, r.actions), status, bar)
    }

    private fun act(r: DownloadRow, act: DownloadRow.Act) {
        val id = r.id
        // 要再確認的，按下確認才記
        if (act != DownloadRow.Act.CANCEL && act != DownloadRow.Act.REMOVE) note(act.label, id)
        when (act) {
            DownloadRow.Act.PAUSE -> work { Downloads.pause(a, id) }
            DownloadRow.Act.RESUME, DownloadRow.Act.RETRY -> work { if (!Downloads.get(a).resume(id)) toast("現在不能開始，請再試一次") }
            DownloadRow.Act.CANCEL -> AlertDialog.Builder(a).setMessage("取消後會刪掉已經下載的部分：\n${r.name}")
                .setPositiveButton("取消下載") { _, _ -> note(act.label, id); work { Downloads.cancel(a, id) } }.setNegativeButton("不要", null).show()
            // 一按就消失又沒紀錄，清單剛好重畫時很容易按錯列（實機 720p 那一列）→ 也要確認
            DownloadRow.Act.REMOVE -> AlertDialog.Builder(a).setMessage("從清單拿掉這一列？已存好的影片不會刪掉。\n${DownloadRow.shortName(r.name)}")
                .setPositiveButton("拿掉") { _, _ -> note(act.label, id); work { Downloads.cancel(a, id) } }.setNegativeButton("不要", null).show()
            // 舊方式要由網頁發動 → 回到那一頁，請使用者再按一次 ⬇
            DownloadRow.Act.OLD -> work { st ->
                val j = st.get(id) ?: return@work
                val page = j.pageUrl ?: return@work
                Downloads.useOldOnce(j.site); Downloads.cancel(a, id)
                toast("請在這一頁再按一次 ⬇。這次用舊方式，下載時要把 App 留在畫面上")
                a.runOnUiThread { dialog?.dismiss(); openPage(page) }
            }
            DownloadRow.Act.PAGE -> work { st -> st.get(id)?.pageUrl?.let { u -> a.runOnUiThread { dialog?.dismiss(); openPage(u) } } }
            DownloadRow.Act.OPEN -> work { st -> open(st.get(id)?.savedUri) }
        }
    }

    private fun open(uri: String?) {
        if (uri == null || MediaShelf(a).state(uri) != Shelf.State.PUBLISHED) { toast("影片已經不在「下載/VideoHelper」了"); return }
        val i = Intent(Intent.ACTION_VIEW).setDataAndType(Uri.parse(uri), "video/mp4").addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
        a.runOnUiThread { runCatching { a.startActivity(i) }.onFailure { toast("手機裡沒有可以播放的 App") } }
    }

    /** 點檔名：看大小、檔案指紋 */
    private fun details(id: String) = work { st ->
        val j = st.get(id) ?: return@work
        val text = listOfNotNull("檔名：${j.name}", "網站：${j.site}", "大小：${DownloadGate.sizeText(j.total)}", j.sha256?.takeIf { j.state == JobState.DONE }?.let { "SHA-256：$it" })
        a.runOnUiThread { AlertDialog.Builder(a).setMessage(text.joinToString("\n\n")).setPositiveButton("關閉", null).show() }
    }
}
