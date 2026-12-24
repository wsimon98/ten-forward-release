package org.tenforward.radio

import android.view.Gravity
import android.view.View
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.ScrollView

/** The bottom sheet that press and hold brings up. Touch anything above it, or Back, to put it away. */
class Sheet(private val a: Host) {
    data class Item(val label: String, val danger: Boolean = false, val go: () -> Unit)

    val view = FrameLayout(a)
    val isOpen: Boolean get() = view.visibility == View.VISIBLE

    init {
        view.setBackgroundColor(0xB8000000.toInt())
        view.visibility = View.GONE
        view.setOnClickListener { close() }
        view.contentDescription = "Close menu"
    }

    fun close() {
        view.visibility = View.GONE
        view.removeAllViews()
    }

    fun menu(title: String, items: List<Item>) {
        val list = Ui.col(a)
        for (it in items) list.addView(Ui.text(a, it.label, 15.5f, if (it.danger) R.color.salmon else R.color.ink).apply {
            gravity = Gravity.CENTER_VERTICAL
            minHeight = Ui.dp(a, 48)
            setPadding(Ui.dp(a, 14), 0, Ui.dp(a, 14), 0)
            background = Ui.touch(Ui.block(a, a.getColor(R.color.panel3), 12))
            isClickable = true
            isFocusable = true
            accessibilityDelegate = Ui.AsButton
            setOnClickListener { _ -> close(); it.go() }
        }, Ui.lp(a, bottom = 6))
        open(title, list)
    }

    fun open(title: String, inside: View) {
        a.hideKeyboard()
        view.removeAllViews()
        val box = Ui.col(a)
        box.background = Ui.block(a, a.getColor(R.color.panel2), 24, 24, 0, 0)
        box.setPadding(Ui.dp(a, 14), Ui.dp(a, 16), Ui.dp(a, 14), Ui.dp(a, 12))
        box.isClickable = true          // a touch on the sheet itself does not close it
        box.addView(Ui.head(a, title.uppercase(), 21f, R.color.orange).apply {
            maxLines = 2
            ellipsize = android.text.TextUtils.TruncateAt.END
            setPadding(Ui.dp(a, 6), 0, Ui.dp(a, 6), Ui.dp(a, 10))
        })
        box.addView(object : ScrollView(a) {
            // as tall as what is in it, but never the whole screen
            override fun onMeasure(w: Int, h: Int) = super.onMeasure(w, View.MeasureSpec.makeMeasureSpec(
                minOf(View.MeasureSpec.getSize(h), (this@Sheet.view.height.takeIf { it > 0 } ?: resources.displayMetrics.heightPixels) * 3 / 4), View.MeasureSpec.AT_MOST))
        }.apply { addView(inside) }, Ui.lp(a))
        view.addView(box, FrameLayout.LayoutParams(Ui.MATCH, Ui.WRAP, Gravity.BOTTOM or Gravity.CENTER_HORIZONTAL))
        view.visibility = View.VISIBLE
        box.requestFocus()
    }
}
