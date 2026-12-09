package io.github.dadanny1122.videohelper

import android.app.Activity
import android.graphics.Color
import android.text.InputType
import android.view.KeyEvent
import android.view.View
import android.view.inputmethod.EditorInfo
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout

/** 兩個引擎共用的極簡外框：網址列＋「⋮」選單鈕＋內容區（PoC 不做完整瀏覽器，D2） */
class Shell(val activity: Activity, onGo: (String) -> Unit, onMenu: (View) -> Unit) {
    val root = LinearLayout(activity).apply { orientation = LinearLayout.VERTICAL; setBackgroundColor(Color.BLACK) }
    val url: EditText = EditText(activity).apply {
        setSingleLine(); inputType = InputType.TYPE_TEXT_VARIATION_URI
        imeOptions = EditorInfo.IME_ACTION_GO
        setTextColor(Color.WHITE); setHintTextColor(Color.GRAY); hint = "輸入網址"
        setOnEditorActionListener { _, id, ev ->
            if (id == EditorInfo.IME_ACTION_GO || ev?.keyCode == KeyEvent.KEYCODE_ENTER) { onGo(normalize(text.toString())); true } else false
        }
    }
    private val menu = Button(activity).apply { text = "⋮"; setOnClickListener { onMenu(it) } }

    init {
        // Android 15 起 App 畫面預設延伸到狀態列底下 → ⋮ 被狀態列蓋住點不到（P2-1／P2-3 實機發現）：留出系統列的空間
        root.setOnApplyWindowInsetsListener { v, insets ->
            if (android.os.Build.VERSION.SDK_INT >= 30) {
                val b = insets.getInsets(android.view.WindowInsets.Type.systemBars() or android.view.WindowInsets.Type.ime())
                v.setPadding(b.left, b.top, b.right, b.bottom)
            } else {
                @Suppress("DEPRECATION")
                v.setPadding(insets.systemWindowInsetLeft, insets.systemWindowInsetTop, insets.systemWindowInsetRight, insets.systemWindowInsetBottom)
            }
            insets
        }
        val bar = LinearLayout(activity).apply { orientation = LinearLayout.HORIZONTAL }
        bar.addView(url, LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f))
        bar.addView(menu, LinearLayout.LayoutParams(LinearLayout.LayoutParams.WRAP_CONTENT, LinearLayout.LayoutParams.WRAP_CONTENT))
        root.addView(bar, LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT))
    }

    fun setContent(v: View) {
        if (root.childCount > 1) root.removeViewAt(1)
        root.addView(v, LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, 0, 1f))
    }

    companion object {
        /** 只接受 https（§7）；沒寫通訊協定就補 https:// */
        fun normalize(s: String): String {
            val t = s.trim()
            return when {
                t.startsWith("https://") || t.startsWith("about:") -> t
                t.startsWith("http://") -> "https://" + t.removePrefix("http://")
                t.contains('.') && !t.contains(' ') -> "https://$t"
                else -> "https://duckduckgo.com/?q=" + java.net.URLEncoder.encode(t, "UTF-8")
            }
        }
        const val HOME = "https://dadanny1122.github.io/video-helper/practice/"
    }
}
