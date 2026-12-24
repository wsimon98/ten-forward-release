package org.tenforward.radio

import android.view.Gravity
import android.view.View
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.SeekBar
import android.widget.TextView
import org.tenforward.radio.Ui.oneLine

private fun clock(ms: Long): String = "%d:%02d".format(ms / 60000, ms / 1000 % 60)

/** What is on, and where: "Heartbreak Motel · Blue Hour", or what the radio is busy with. */
private fun where(a: Host): String {
    if (Radio.status.isNotEmpty()) return Radio.status
    val st = a.station(Radio.stationId) ?: return Radio.stationName.ifEmpty { "Pick a channel" }
    return listOf(st.name, st.second, if (Radio.live) "Live" else "").filter { it.isNotEmpty() }.joinToString(" · ")
}

/** The bar above the tabs, on every screen. Tap it for the full player. */
class MiniPlayer(private val a: Host) {
    val view: LinearLayout = Ui.row(a)
    private val mark = View(a)
    private val title = Ui.text(a, "", 14.5f).oneLine().apply { typeface = android.graphics.Typeface.DEFAULT_BOLD }
    private val sub = Ui.text(a, "", 12f, R.color.muted).oneLine()
    private val play = Ui.button(a, "", R.color.panel3, R.color.orange, 14f, 14, 44) { a.playPause() }

    init {
        view.background = Ui.touch(Ui.block(a, a.getColor(R.color.panel2), 16))
        view.setPadding(Ui.dp(a, 12), Ui.dp(a, 6), Ui.dp(a, 6), Ui.dp(a, 6))
        view.minimumHeight = Ui.dp(a, 56)
        view.addView(mark, Ui.lp(a, 10, 36))
        val words = Ui.col(a)
        words.addView(title)
        words.addView(sub)
        view.addView(words, Ui.share(a, 1f, start = 10))
        view.addView(play, Ui.lp(a, 66, 44, start = 8))
        view.setOnClickListener { a.player.open() }
    }

    fun draw() {
        val on = Radio.song
        title.text = on?.title ?: "Nothing playing"
        sub.text = where(a)
        mark.background = Ui.block(a, Lcars.color(a, a.tuned()?.color ?: "orange"), 5)
        play.text = if (Radio.playing) "PAUSE" else "PLAY"
        view.contentDescription = "Now playing: ${title.text}, ${sub.text}. Open the player."
    }
}

/** The full player, over everything. */
class PlayerPanel(private val a: Host) {
    val view = FrameLayout(a)
    val isOpen: Boolean get() = view.visibility == View.VISIBLE

    private lateinit var block: LinearLayout
    private lateinit var sub: TextView
    private lateinit var title: TextView
    private lateinit var cover: TextView
    private lateinit var live: TextView
    private lateinit var seek: SeekBar
    private lateinit var at: TextView
    private lateinit var left: TextView
    private lateinit var play: TextView
    private lateinit var heart: TextView
    private var dragging = false

    init {
        view.setBackgroundColor(a.getColor(R.color.bg))
        view.isClickable = true         // nothing under it can be touched
        view.visibility = View.GONE
    }

    fun build(wide: Boolean) {
        view.removeAllViews()
        view.visibility = View.GONE
        dragging = false
        val top = Ui.row(a)
        top.addView(Ui.button(a, "CLOSE", R.color.blue, R.color.bg) { close() }.apply { minWidth = Ui.dp(a, 96) })
        top.addView(View(a), Ui.share(a, 1f, 1))
        live = Ui.button(a, "", R.color.red, R.color.bg) { liveTapped() }
        top.addView(live)

        block = Ui.col(a).apply {
            gravity = Gravity.BOTTOM
            setPadding(Ui.dp(a, 22), Ui.dp(a, 18), Ui.dp(a, 22), Ui.dp(a, 20))
        }
        sub = Ui.text(a, "", 15f, R.color.bg).apply { typeface = Ui.semi(a) }
        title = Ui.head(a, "", if (wide) 30f else 38f, R.color.bg).apply { maxLines = if (wide) 3 else 5; ellipsize = android.text.TextUtils.TruncateAt.END }
        cover = Ui.text(a, "", 14f, R.color.bg)
        block.addView(sub)
        block.addView(title, Ui.lp(a, top = 6))
        block.addView(cover, Ui.lp(a, top = 6))

        seek = SeekBar(a).apply {
            max = 1000
            minimumHeight = Ui.dp(a, 44)
            progressTintList = a.getColorStateList(R.color.orange)
            thumbTintList = a.getColorStateList(R.color.orange)
            contentDescription = "Place in the song"
            setOnSeekBarChangeListener(object : SeekBar.OnSeekBarChangeListener {
                override fun onProgressChanged(sb: SeekBar, p: Int, fromUser: Boolean) {}
                override fun onStartTrackingTouch(sb: SeekBar) { dragging = true }
                override fun onStopTrackingTouch(sb: SeekBar) {
                    dragging = false
                    if (Radio.live) return      // a live channel cannot be wound: everyone is at the same place
                    val total = PlaybackService.instance?.position()?.second ?: 0L
                    if (total > 0) a.service { it.seekWithin(total * sb.progress / 1000) }
                }
            })
        }
        at = Ui.text(a, "0:00", 12.5f, R.color.muted)
        left = Ui.text(a, "", 12.5f, R.color.muted)
        val times = Ui.row(a)
        times.addView(at)
        times.addView(View(a), Ui.share(a, 1f, 1))
        times.addView(left)

        val h = if (wide) 60 else 68
        val moves = Ui.row(a)
        fun move(label: String, bg: Int, size: Float, tl: Int, tr: Int, tap: () -> Unit) = Ui.button(a, label, bg, R.color.bg, size, 0, h, tap).apply {
            typeface = Ui.bold(a)
            background = Ui.touch(Ui.block(a, a.getColor(bg), tl, tr, tr, tl))
        }
        moves.addView(move("BACK", R.color.lav, 18f, 34, 0) {
            if (Radio.live) a.toast("A live channel has no going back. Tap LIVE to play on your own, then you can.", long = true)
            else a.service { it.previous() }
        }, Ui.share(a, 1f))
        play = move("PLAY", R.color.orange, 22f, 0, 0) { a.playPause() }
        moves.addView(play, Ui.share(a, 1.4f, start = 8))
        moves.addView(move("NEXT", R.color.lav, 18f, 0, 34) { a.service { it.skip() } }, Ui.share(a, 1f, start = 8))

        fun act(label: String, tap: (Song) -> Unit) = Ui.button(a, label, R.color.panel2, R.color.ink, 14f, 14, 52) {
            Radio.song?.let(tap) ?: a.toast("Nothing is playing")
        }.apply { setPadding(0, 0, 0, 0) }
        val acts = Ui.row(a)
        heart = act("HEART") { a.songActions.heart(it) }
        acts.addView(heart, Ui.share(a, 1f))
        acts.addView(act("LYRICS") { a.songActions.lyrics(it) }, Ui.share(a, 1f, start = 8))
        acts.addView(act("DOWNLOAD") { a.download(it) }, Ui.share(a, 1f, start = 8))
        acts.addView(act("MORE LIKE IT") { a.songActions.moreLike(it) }, Ui.share(a, 1f, start = 8))

        val controls = Ui.col(a)
        controls.gravity = Gravity.CENTER_VERTICAL
        controls.addView(seek, Ui.lp(a))
        controls.addView(times)
        controls.addView(moves, Ui.lp(a, top = 12))
        controls.addView(acts, Ui.lp(a, top = 12))

        val all = Ui.col(a)
        all.setPadding(Ui.dp(a, 18), Ui.dp(a, 14), Ui.dp(a, 18), Ui.dp(a, 14))
        all.addView(top)
        if (wide) {
            val across = LinearLayout(a)
            across.addView(block, LinearLayout.LayoutParams(0, Ui.MATCH, 1f))
            across.addView(controls, LinearLayout.LayoutParams(0, Ui.MATCH, 1.2f).apply { marginStart = Ui.dp(a, 16) })
            all.addView(across, LinearLayout.LayoutParams(Ui.MATCH, 0, 1f).apply { topMargin = Ui.dp(a, 10) })
        } else {
            all.addView(block, LinearLayout.LayoutParams(Ui.MATCH, 0, 1f).apply { topMargin = Ui.dp(a, 14); bottomMargin = Ui.dp(a, 8) })
            all.addView(controls)
        }
        view.addView(all, FrameLayout.LayoutParams(Ui.MATCH, Ui.MATCH))
    }

    fun open() {
        a.hideKeyboard()
        view.visibility = View.VISIBLE
        draw()
        tick()
    }

    fun close() {
        view.visibility = View.GONE
    }

    fun draw() {
        if (!isOpen) return
        val song = Radio.song
        val st = a.tuned()
        block.background = Ui.block(a, Lcars.color(a, st?.color ?: "orange"), 28)
        sub.text = where(a) + if (Radio.live && Radio.liveListeners > 1) " · ${Radio.liveListeners} listening" else ""
        title.text = (song?.title ?: "Nothing playing").uppercase()
        cover.text = song?.coverLine() ?: ""
        cover.visibility = if (cover.text.isEmpty()) View.GONE else View.VISIBLE
        play.text = if (Radio.playing) "PAUSE" else "PLAY"
        heart.text = if (Radio.liked) "HEARTED" else "HEART"
        heart.setTextColor(a.getColor(if (Radio.liked) R.color.orange else R.color.ink))
        seek.isEnabled = !Radio.live
        // only on a live channel: this phone's own way out of step, and back in
        val liveChannel = Radio.live || (st?.live == true && Radio.stationId == st.id)
        live.visibility = if (liveChannel) View.VISIBLE else View.INVISIBLE
        live.text = if (Prefs.followLive) "LIVE" else "ON YOUR OWN"
        Ui.repaint(live, if (Prefs.followLive) R.color.red else R.color.panel3, if (Prefs.followLive) R.color.bg else R.color.ink)
        live.contentDescription = if (Prefs.followLive) "Live, in step with everyone. Tap to play on your own." else "Playing on your own. Tap to rejoin the live channel."
    }

    private fun liveTapped() {
        val on = !Prefs.followLive
        Prefs.followLive = on
        a.service { it.followLive(on) }
        a.toast(if (on) "Back in step with everyone" else "Playing on your own on this phone. Tap again to rejoin.", long = true)
        a.onRadio()
    }

    /** Once a second while the app is showing. */
    fun tick() {
        if (!isOpen) return
        val p = PlaybackService.instance?.position()
        val pos = p?.first ?: 0L
        val total = (p?.second ?: 0L).takeIf { it > 0 } ?: ((Radio.song?.durationS ?: 0.0) * 1000).toLong()
        if (total <= 0) {
            seek.progress = 0
            at.text = "0:00"
            left.text = ""
            return
        }
        if (!dragging) seek.progress = (pos.coerceAtMost(total) * 1000 / total).toInt()
        at.text = clock(pos)
        left.text = "-" + clock((total - pos).coerceAtLeast(0L))
    }
}
