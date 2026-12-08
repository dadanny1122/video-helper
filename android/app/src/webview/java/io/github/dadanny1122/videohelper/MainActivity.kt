package io.github.dadanny1122.videohelper

import android.app.Activity
import android.os.Bundle
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.PopupMenu

class MainActivity : Activity() {
    private lateinit var shell: Shell
    private lateinit var web: WebView

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        web = WebView(this).apply {
            settings.javaScriptEnabled = true
            settings.domStorageEnabled = true
            settings.mediaPlaybackRequiresUserGesture = true
            webViewClient = WebViewClient()
        }
        shell = Shell(this, { web.loadUrl(it) }) { anchor ->
            PopupMenu(this, anchor).apply {
                menu.add("上一頁").setOnMenuItemClickListener { web.goBack(); true }
                menu.add("重新整理").setOnMenuItemClickListener { web.reload(); true }
                show()
            }
        }
        shell.setContent(web)
        setContentView(shell.root)
        web.loadUrl(Shell.HOME)
    }
}
