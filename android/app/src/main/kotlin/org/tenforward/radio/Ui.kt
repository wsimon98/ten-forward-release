package org.tenforward.radio

import android.content.Context
import android.content.res.ColorStateList
import android.graphics.Typeface
import android.graphics.drawable.Drawable
import android.graphics.drawable.GradientDrawable
import android.graphics.drawable.RippleDrawable
import android.text.InputType
import android.text.TextUtils
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.view.inputmethod.EditorInfo
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import androidx.core.content.res.ResourcesCompat

/** The pieces every screen of app 2.0 is built from: black ground, blocks of colour, condensed headings. */
object Ui {
    const val MATCH = ViewGroup.LayoutParams.MATCH_PARENT
    const val WRAP = ViewGroup.LayoutParams.WRAP_CONTENT

    fun dp(c: Context, v: Int): Int = Math.round(v * c.resources.displayMetrics.density)

    private var boldFace: Typeface? = null
    private var semiFace: Typeface? = null

    /** Antonio, bundled. Were it ever missing, the phone's own condensed face stands in. */
    private fun load(c: Context, id: Int): Typeface = try {
        ResourcesCompat.getFont(c, id)
    } catch (e: Exception) {
        null
    } ?: Typeface.create("sans-serif-condensed", Typeface.BOLD)

    fun bold(c: Context): Typeface = boldFace ?: load(c, R.font.antonio_bold).also { boldFace = it }
    fun semi(c: Context): Typeface = semiFace ?: load(c, R.font.antonio_semi).also { semiFace = it }

    /** A filled block, each corner its own radius in dp (top left, top right, bottom right, bottom left). */
    fun block(c: Context, color: Int, tl: Int, tr: Int = tl, br: Int = tl, bl: Int = tl): GradientDrawable =
        GradientDrawable().apply {
            setColor(color)
            val r = listOf(tl, tr, br, bl).map { dp(c, it).toFloat() }
            cornerRadii = floatArrayOf(r[0], r[0], r[1], r[1], r[2], r[2], r[3], r[3])
        }

    fun touch(d: Drawable): Drawable = RippleDrawable(ColorStateList.valueOf(0x55FFFFFF), d, d.constantState?.newDrawable())

    fun text(c: Context, s: CharSequence, size: Float, color: Int = R.color.ink): TextView = TextView(c).apply {
        text = s
        textSize = size
        setTextColor(c.getColor(color))
    }

    fun head(c: Context, s: CharSequence, size: Float, color: Int = R.color.ink): TextView = text(c, s, size, color).apply {
        typeface = bold(c)
        includeFontPadding = false
    }

    /** A button is a block of colour with a condensed word on it, never smaller than a thumb. */
    fun button(c: Context, s: CharSequence, bg: Int, fg: Int, size: Float = 16f, radius: Int = 22, minH: Int = 48, tap: () -> Unit): TextView =
        TextView(c).apply {
            text = s
            textSize = size
            typeface = semi(c)
            setTextColor(c.getColor(fg))
            gravity = Gravity.CENTER
            minHeight = dp(c, minH)
            setPadding(dp(c, 12), dp(c, 4), dp(c, 12), dp(c, 4))
            background = touch(block(c, c.getColor(bg), radius))
            isClickable = true
            isFocusable = true
            accessibilityDelegate = AsButton
            setOnClickListener { tap() }
        }

    object AsButton : View.AccessibilityDelegate() {
        override fun onInitializeAccessibilityNodeInfo(host: View, info: android.view.accessibility.AccessibilityNodeInfo) {
            super.onInitializeAccessibilityNodeInfo(host, info)
            info.className = "android.widget.Button"
        }
    }

    fun repaint(v: TextView, bg: Int, fg: Int, radius: Int = 22) {
        v.background = touch(block(v.context, v.context.getColor(bg), radius))
        v.setTextColor(v.context.getColor(fg))
    }

    fun col(c: Context): LinearLayout = LinearLayout(c).apply { orientation = LinearLayout.VERTICAL }

    fun row(c: Context): LinearLayout = LinearLayout(c).apply {
        orientation = LinearLayout.HORIZONTAL
        gravity = Gravity.CENTER_VERTICAL
        isBaselineAligned = false
    }

    fun lp(c: Context, w: Int = MATCH, h: Int = WRAP, weight: Float = 0f, top: Int = 0, start: Int = 0, bottom: Int = 0): LinearLayout.LayoutParams =
        LinearLayout.LayoutParams(if (w > 0) dp(c, w) else w, if (h > 0) dp(c, h) else h, weight).apply {
            topMargin = dp(c, top)
            marginStart = dp(c, start)
            bottomMargin = dp(c, bottom)
        }

    /** A width shared out by weight. */
    fun share(c: Context, weight: Float, h: Int = WRAP, start: Int = 0): LinearLayout.LayoutParams =
        LinearLayout.LayoutParams(0, if (h > 0) dp(c, h) else h, weight).apply { marginStart = dp(c, start) }

    fun scroll(c: Context, inside: View): ScrollView = ScrollView(c).apply {
        isFillViewport = true
        isVerticalScrollBarEnabled = false
        clipToPadding = false
        setPadding(dp(c, 14), dp(c, 6), dp(c, 14), dp(c, 14))
        addView(inside, ViewGroup.LayoutParams(MATCH, WRAP))
    }

    fun label(c: Context, s: String): TextView = text(c, s, 12.5f, R.color.peach)

    fun field(c: Context, hint: String, lines: Int = 1, max: Int = 0): EditText = EditText(c).apply {
        this.hint = hint
        textSize = 15f
        setTextColor(c.getColor(R.color.ink))
        setHintTextColor(c.getColor(R.color.dim))
        minHeight = dp(c, 48)
        setPadding(dp(c, 12), dp(c, 8), dp(c, 12), dp(c, 8))
        background = block(c, c.getColor(R.color.panel), 12).apply { setStroke(dp(c, 2), 0xFF333333.toInt()) }
        if (lines > 1) {
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_MULTI_LINE or InputType.TYPE_TEXT_FLAG_CAP_SENTENCES
            minLines = lines
            gravity = Gravity.TOP
        } else {
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_CAP_SENTENCES
            setSingleLine()
        }
        if (max > 0) filters = arrayOf(android.text.InputFilter.LengthFilter(max))
    }

    fun search(c: Context, hint: String, changed: (String) -> Unit): EditText = field(c, hint).apply {
        inputType = InputType.TYPE_CLASS_TEXT
        imeOptions = EditorInfo.IME_ACTION_SEARCH or EditorInfo.IME_FLAG_NO_EXTRACT_UI
        background = block(c, c.getColor(R.color.panel), 24).apply { setStroke(dp(c, 2), c.getColor(R.color.blue)) }
        setPadding(dp(c, 18), dp(c, 6), dp(c, 18), dp(c, 6))
        contentDescription = hint
        addTextChangedListener(object : android.text.TextWatcher {
            override fun beforeTextChanged(s: CharSequence?, start: Int, count: Int, after: Int) {}
            override fun onTextChanged(s: CharSequence?, start: Int, before: Int, count: Int) {}
            override fun afterTextChanged(s: android.text.Editable?) = changed(s?.toString()?.trim() ?: "")
        })
    }

    /** One line that ends in dots instead of wrapping. */
    fun TextView.oneLine(): TextView = apply {
        maxLines = 1
        ellipsize = TextUtils.TruncateAt.END
    }

    fun live(st: Station): String = if (st.live) "LIVE" else "PICK"
}
