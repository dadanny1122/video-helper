package io.github.dadanny1122.videohelper

import android.app.Activity
import android.app.AlertDialog
import android.widget.EditText
import org.mozilla.geckoview.GeckoResult
import org.mozilla.geckoview.GeckoSession
import org.mozilla.geckoview.GeckoSession.PromptDelegate.AlertPrompt
import org.mozilla.geckoview.GeckoSession.PromptDelegate.ButtonPrompt
import org.mozilla.geckoview.GeckoSession.PromptDelegate.PromptResponse
import org.mozilla.geckoview.GeckoSession.PromptDelegate.TextPrompt

/** 網頁的 alert／confirm／prompt（腳本下載前會 confirm；Violentmonkey 安裝頁也會用） */
class Prompts(private val a: Activity) : GeckoSession.PromptDelegate {
    override fun onAlertPrompt(session: GeckoSession, prompt: AlertPrompt): GeckoResult<PromptResponse> {
        val r = GeckoResult<PromptResponse>()
        AlertDialog.Builder(a).setMessage(prompt.message ?: "").setPositiveButton("確定") { _, _ -> r.complete(prompt.dismiss()) }
            .setOnCancelListener { r.complete(prompt.dismiss()) }.show()
        return r
    }

    override fun onButtonPrompt(session: GeckoSession, prompt: ButtonPrompt): GeckoResult<PromptResponse> {
        val r = GeckoResult<PromptResponse>()
        AlertDialog.Builder(a).setMessage(prompt.message ?: "")
            .setPositiveButton("確定") { _, _ -> r.complete(prompt.confirm(ButtonPrompt.Type.POSITIVE)) }
            .setNegativeButton("取消") { _, _ -> r.complete(prompt.confirm(ButtonPrompt.Type.NEGATIVE)) }
            .setOnCancelListener { r.complete(prompt.dismiss()) }.show()
        return r
    }

    override fun onTextPrompt(session: GeckoSession, prompt: TextPrompt): GeckoResult<PromptResponse> {
        val r = GeckoResult<PromptResponse>()
        val input = EditText(a).apply { filters = arrayOf(android.text.InputFilter.LengthFilter(10000)); setText(prompt.defaultValue ?: "") }
        AlertDialog.Builder(a).setMessage(prompt.message ?: "").setView(input)
            .setPositiveButton("確定") { _, _ -> r.complete(prompt.confirm(input.text.toString())) }
            .setNegativeButton("取消") { _, _ -> r.complete(prompt.dismiss()) }
            .setOnCancelListener { r.complete(prompt.dismiss()) }.show()
        return r
    }
}
