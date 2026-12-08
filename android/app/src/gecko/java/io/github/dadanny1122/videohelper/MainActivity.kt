package io.github.dadanny1122.videohelper

import android.app.Activity
import android.os.Bundle
import android.widget.PopupMenu
import org.mozilla.geckoview.GeckoRuntime
import org.mozilla.geckoview.GeckoSession
import org.mozilla.geckoview.GeckoView

class MainActivity : Activity() {
    private lateinit var shell: Shell
    private lateinit var view: GeckoView
    private val session = GeckoSession()

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        shell = Shell(this, { session.loadUri(it) }) { anchor ->
            PopupMenu(this, anchor).apply {
                menu.add("上一頁").setOnMenuItemClickListener { session.goBack(); true }
                menu.add("重新整理").setOnMenuItemClickListener { session.reload(); true }
                show()
            }
        }
        view = GeckoView(this)
        shell.setContent(view)
        setContentView(shell.root)
        session.open(runtime(this))
        view.setSession(session)
        session.loadUri(Shell.HOME)
    }

    companion object {
        private var rt: GeckoRuntime? = null
        fun runtime(a: Activity): GeckoRuntime = rt ?: GeckoRuntime.create(a.applicationContext).also { rt = it }
    }
}
