package org.tenforward.radio

import android.annotation.SuppressLint
import android.content.Context
import android.graphics.Canvas
import android.graphics.Paint
import android.util.AttributeSet
import android.view.MotionEvent
import android.view.View
import android.widget.LinearLayout
import android.widget.TextView

/** The three-way mix: one bar with two edges to drag, and - and + for each kind. It always totals 100. */
class MixView @JvmOverloads constructor(c: Context, attrs: AttributeSet? = null) : LinearLayout(c, attrs) {
    var mix: Mix = Mix(0, 0)
        private set
    /** True once a person has changed it, so a form never writes back a mix nobody touched. */
    var touched = false
        private set

    private val bar = Bar(c)
    private val numbers = ArrayList<TextView>()

    private companion object {
        val KINDS = listOf(
            Triple("Full covers", "A real song, all its words, in this channel's sound", R.color.orange),
            Triple("Real chorus, new verses", "Keeps a real song's chorus and writes the rest", R.color.lav),
            Triple("Original", "Every word written new", R.color.blue),
        )
    }

    init {
        orientation = VERTICAL
        addView(bar, Ui.lp(c, h = 48))
        KINDS.forEachIndexed { k, (name, about, color) ->
            val row = Ui.row(c)
            val words = Ui.col(c)
            words.addView(Ui.text(c, name, 14f, color))
            words.addView(Ui.text(c, about, 12f, R.color.muted))
            row.addView(words, Ui.share(c, 1f))
            val num = Ui.head(c, "", 18f, color).apply { gravity = android.view.Gravity.CENTER }
            numbers.add(num)
            row.addView(Ui.button(c, "−", R.color.panel3, R.color.ink, 20f, 12) { change(mix.nudge(k, -5)) }
                .apply { contentDescription = "Less: $name" }, Ui.lp(c, 48, 48))
            row.addView(num, Ui.lp(c, 52))
            row.addView(Ui.button(c, "+", R.color.panel3, R.color.ink, 20f, 12) { change(mix.nudge(k, 5)) }
                .apply { contentDescription = "More: $name" }, Ui.lp(c, 48, 48))
            addView(row, Ui.lp(c, top = 8))
        }
        draw()
    }

    fun set(m: Mix) {
        mix = m
        touched = false
        draw()
    }

    private fun change(m: Mix) {
        if (m == mix) return
        mix = m
        touched = true
        draw()
    }

    private fun draw() {
        listOf(mix.covers, mix.verses, mix.originals).forEachIndexed { i, n -> numbers[i].text = "$n%" }
        bar.contentDescription = mix.line()
        bar.invalidate()
    }

    private inner class Bar(c: Context) : View(c) {
        private val fill = Paint(Paint.ANTI_ALIAS_FLAG)
        private val word = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            typeface = Ui.semi(c)
            textSize = 14 * resources.displayMetrics.scaledDensity
            textAlign = Paint.Align.CENTER
            color = c.getColor(R.color.bg)
        }
        private val clip = android.graphics.Path()
        private var edge = -1

        override fun onDraw(canvas: Canvas) {
            val r = Ui.dp(context, 12).toFloat()
            clip.reset()
            clip.addRoundRect(0f, 0f, width.toFloat(), height.toFloat(), r, r, android.graphics.Path.Direction.CW)
            canvas.clipPath(clip)
            var x = 0f
            val parts = listOf(Triple(mix.covers, "COVERS", R.color.orange), Triple(mix.verses, "NEW VERSES", R.color.lav), Triple(mix.originals, "ORIGINAL", R.color.blue))
            for ((n, name, color) in parts) {
                if (n <= 0) continue
                val w = width * n / 100f
                fill.color = context.getColor(color)
                canvas.drawRect(x, 0f, x + w, height.toFloat(), fill)
                val text = listOf("$name $n", "$n").firstOrNull { word.measureText(it) + Ui.dp(context, 8) < w }
                if (text != null) canvas.drawText(text, x + w / 2, height / 2f - (word.ascent() + word.descent()) / 2, word)
                x += w
            }
        }

        @SuppressLint("ClickableViewAccessibility")     // the same change can be made with the - and + buttons
        override fun onTouchEvent(e: MotionEvent): Boolean {
            if (!isEnabled || width == 0) return false
            val at = Math.round(e.x * 20f / width) * 5
            when (e.actionMasked) {
                MotionEvent.ACTION_DOWN -> {
                    parent?.requestDisallowInterceptTouchEvent(true)
                    val raw = e.x * 100f / width
                    val a = mix.covers
                    val b = mix.covers + mix.verses
                    // both edges in one place: the side touched says which one is meant
                    edge = if (a == b) (if (raw < a) 0 else 1) else if (Math.abs(raw - a) <= Math.abs(raw - b)) 0 else 1
                    return true         // a tap alone changes nothing; only a drag does
                }
                MotionEvent.ACTION_MOVE -> change(mix.edge(edge, at))
                MotionEvent.ACTION_UP, MotionEvent.ACTION_CANCEL -> edge = -1
            }
            return true
        }
    }
}
