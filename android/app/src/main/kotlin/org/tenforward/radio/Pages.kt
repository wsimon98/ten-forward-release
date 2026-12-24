package org.tenforward.radio

import android.content.Intent
import android.net.Uri
import android.view.View
import android.view.ViewGroup
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.TextView
import androidx.recyclerview.widget.LinearLayoutManager
import androidx.recyclerview.widget.RecyclerView
import org.tenforward.radio.Ui.oneLine

/** Why there is no channel to show. */
private fun nothing(a: MainActivity): String =
    if (a.stations.isEmpty()) "Your channels show up here once Ten Forward answers."
    else "Every channel is hidden on this phone. More, Hidden channels brings them back."

/** Radio: the channel you are on as one big card, FLIP either way, and every channel on a quick dial. */
class RadioPage(private val a: MainActivity, private val wide: Boolean) : MainActivity.Page {
    private val card = Ui.col(a)
    private val top = Ui.text(a, "", 15f, R.color.bg).apply { typeface = Ui.semi(a); letterSpacing = 0.05f }
    private val name = Ui.head(a, "", 44f, R.color.bg)
    private val about = Ui.text(a, "", 14f, R.color.bg).apply { maxLines = if (wide) 1 else 4; ellipsize = android.text.TextUtils.TruncateAt.END }
    private val now = Ui.text(a, "", 14f, R.color.bg).apply { typeface = android.graphics.Typeface.DEFAULT_BOLD; maxLines = if (wide) 1 else 2; ellipsize = android.text.TextUtils.TruncateAt.END }
    private val dial = Ui.col(a)
    private val empty = Ui.text(a, "Your channels show up here once Ten Forward answers.", 14f, R.color.muted)
    private var showing: String? = null         // the channel on the card; it runs ahead of the radio while flipping
    private var flip: Runnable? = null
    private var drawn: List<Any> = emptyList()
    private val keys = ArrayList<Pair<Station, TextView>>()

    override val view: View

    init {
        val pad = Ui.dp(a, if (wide) 14 else 20)
        card.setPadding(pad, pad, pad, pad)
        card.minimumHeight = Ui.dp(a, if (wide) 130 else 250)
        card.addView(top)
        card.addView(name, Ui.lp(a, top = 6))
        card.addView(about, Ui.lp(a, top = if (wide) 4 else 8))
        card.addView(now, Ui.lp(a, top = if (wide) 6 else 10))
        card.setOnClickListener {
            val st = shown() ?: return@setOnClickListener
            if (Radio.stationId == st.id && Radio.song != null) a.player.open() else a.play(st)
        }
        card.setOnLongClickListener { v -> shown()?.let { a.channelActions.menu(v, it) }; true }

        val flips = Ui.row(a)
        fun key(label: String, bg: Int, l: Int, r: Int, tap: () -> Unit) = Ui.button(a, label, bg, R.color.bg, 19f, 0, if (wide) 52 else 64, tap).apply {
            typeface = Ui.bold(a)
            background = Ui.touch(Ui.block(a, a.getColor(bg), l, r, r, l))
        }
        flips.addView(key("◀ FLIP", R.color.lav, 32, 0) { flip(-1) }.apply { contentDescription = "Flip to the channel before" }, Ui.share(a, 1f))
        flips.addView(key("SEE SONGS", R.color.peach, 0, 0) { shown()?.let { a.openChannel(it.id) } }, Ui.share(a, 1.2f, start = 8))
        flips.addView(key("FLIP ▶", R.color.lav, 0, 32) { flip(1) }.apply { contentDescription = "Flip to the next channel" }, Ui.share(a, 1f, start = 8))

        val left = Ui.col(a)
        left.addView(card, Ui.lp(a))
        left.addView(flips, Ui.lp(a, top = if (wide) 8 else 12))
        val right = Ui.col(a)
        right.addView(Ui.head(a, "QUICK DIAL", 15f, R.color.blue).apply { letterSpacing = 0.05f })
        right.addView(empty, Ui.lp(a, top = 8))
        right.addView(dial, Ui.lp(a, top = 8))
        view = if (wide) LinearLayout(a).apply {
            addView(Ui.scroll(a, left), LinearLayout.LayoutParams(0, Ui.MATCH, 1f))
            addView(Ui.scroll(a, right), LinearLayout.LayoutParams(0, Ui.MATCH, 1f))
        } else {
            left.addView(right, Ui.lp(a, top = 16))
            Ui.scroll(a, left)
        }
    }

    private fun shown(): Station? = a.station(showing) ?: a.tuned()

    /** The card turns at once; the radio follows when the flipping stops, so ten flips are one tune. */
    private fun flip(by: Int) {
        val list = a.stations.shown()
        if (list.isEmpty()) return
        val at = list.indexOfFirst { it.id == shown()?.id }
        val i = if (at < 0 && by > 0) -1 else at.coerceAtLeast(0)      // from a hidden one: the first, or the last
        val st = list[(i + by + list.size) % list.size]
        showing = st.id
        draw()
        flip?.let { a.main.removeCallbacks(it) }
        flip = Runnable { flip = null; a.play(a.station(st.id) ?: st) }.also { a.main.postDelayed(it, 600) }
    }

    override fun onStations() {
        val seen = a.stations.shown()
        if (seen.none { it.id == showing } && Radio.song == null) showing = null       // hidden since
        val look = seen.map { listOf(it.id, it.name, it.color) }
        empty.text = nothing(a)
        empty.visibility = if (seen.isEmpty()) View.VISIBLE else View.GONE
        if (look != drawn) {
            drawn = look
            dial.removeAllViews()
            keys.clear()
            for (four in seen.chunked(4)) {
                val row = Ui.row(a)
                four.forEachIndexed { i, st ->
                    val b = Ui.button(a, st.name, R.color.panel2, R.color.bg, 14f, 14, 60) {
                        flip?.let { a.main.removeCallbacks(it) }
                        flip = null
                        showing = st.id
                        draw()
                        a.play(a.station(st.id) ?: st)
                    }
                    b.setPadding(Ui.dp(a, 4), Ui.dp(a, 4), Ui.dp(a, 4), Ui.dp(a, 4))
                    b.maxLines = 2
                    b.ellipsize = android.text.TextUtils.TruncateAt.END
                    b.contentDescription = listOf(st.name, st.second).filter { it.isNotEmpty() }.joinToString(", ")
                    b.setOnLongClickListener { v -> a.station(st.id)?.let { a.channelActions.menu(v, it) }; true }
                    keys.add(st to b)
                    row.addView(b, Ui.share(a, 1f, 60, if (i > 0) 8 else 0))
                }
                repeat(4 - four.size) { row.addView(View(a), Ui.share(a, 1f, 60, 8)) }
                dial.addView(row, Ui.lp(a, bottom = 8))
            }
        }
        draw()
    }

    override fun onRadio() {
        if (flip == null) showing = Radio.stationId ?: showing      // tuned from somewhere else: the car, another tab
        draw()
    }

    private fun draw() {
        val st = shown()
        val color = Lcars.color(a, st?.color ?: "orange")
        card.background = Ui.touch(Ui.block(a, color, 26))
        if (st == null) {
            top.text = "TEN FORWARD"
            name.text = "NO CHANNELS YET"
            about.text = ""
            now.text = ""
        } else {
            top.text = listOf(st.second, Ui.live(st)).filter { it.isNotEmpty() }.joinToString(" · ").uppercase()
            name.text = st.name.uppercase()
            name.textSize = when { wide -> 30f; st.name.length > 18 -> 34f; else -> 44f }
            about.text = st.description
            now.text = when {
                Radio.stationId == st.id && Radio.status.isNotEmpty() -> Radio.status
                Radio.stationId == st.id && Radio.song != null -> (if (Radio.playing) "Now: " else "Paused: ") + Radio.song?.title
                flip != null -> "Tuning…"
                else -> "Tap to play"
            }
        }
        card.contentDescription = "${name.text}. ${top.text}. ${now.text}"
        for ((s, b) in keys) {
            val d = Ui.block(a, Lcars.color(a, s.color), 14)
            if (s.id == st?.id) d.setStroke(Ui.dp(a, 4), a.getColor(R.color.ink))
            b.background = Ui.touch(d)
            b.isSelected = s.id == st?.id
        }
    }

    override fun close() {
        flip?.let { a.main.removeCallbacks(it) }
    }
}

/** Channels: every channel the server sends, main name large, colour name small, with a search box. */
class ChannelsPage(private val a: MainActivity) : MainActivity.Page {
    private var find = ""
    private val rows = Rows()
    private val none = Ui.text(a, "", 14f, R.color.muted)
    override val view: LinearLayout = Ui.col(a)

    init {
        view.setPadding(Ui.dp(a, 14), Ui.dp(a, 4), Ui.dp(a, 14), 0)
        view.addView(Ui.search(a, "Find a channel: name, color or sound") { find = it; draw() })
        view.addView(none, Ui.lp(a, top = 14))
        view.addView(RecyclerView(a).apply {
            layoutManager = LinearLayoutManager(a)
            adapter = rows
            clipToPadding = false
            setPadding(0, Ui.dp(a, 8), 0, Ui.dp(a, 8))
        }, LinearLayout.LayoutParams(Ui.MATCH, 0, 1f))
    }

    override fun onStations() = draw()
    override fun onRadio() = rows.notifyDataSetChanged()

    private fun draw() {
        val words = find.lowercase().split(' ').filter { it.isNotEmpty() }
        rows.items = a.stations.shown().filter { st ->
            val hay = listOf(st.name, st.second, st.color, st.description, st.list("style_prompts", " ")).joinToString(" ").lowercase()
            words.all { hay.contains(it) }
        }
        rows.notifyDataSetChanged()
        none.text = if (a.stations.shown().isEmpty()) nothing(a) else "No channel matches \"$find\"."
        none.visibility = if (rows.items.isEmpty()) View.VISIBLE else View.GONE
    }

    private inner class Row(val box: LinearLayout, val mark: View, val name: TextView, val sub: TextView, val chip: TextView) : RecyclerView.ViewHolder(box)

    private inner class Rows : RecyclerView.Adapter<Row>() {
        var items: List<Station> = emptyList()
        override fun getItemCount() = items.size

        override fun onCreateViewHolder(parent: ViewGroup, viewType: Int): Row {
            val box = Ui.row(a)
            box.minimumHeight = Ui.dp(a, 66)
            box.clipToOutline = true
            box.layoutParams = RecyclerView.LayoutParams(Ui.MATCH, Ui.WRAP).apply { bottomMargin = Ui.dp(a, 8) }
            val mark = View(a)
            box.addView(mark, LinearLayout.LayoutParams(Ui.dp(a, 16), Ui.MATCH))
            val words = Ui.col(a)
            words.setPadding(0, Ui.dp(a, 8), 0, Ui.dp(a, 8))
            val name = Ui.head(a, "", 21f).oneLine()
            val sub = Ui.text(a, "", 12.5f, R.color.muted).oneLine()
            words.addView(name)
            words.addView(sub, Ui.lp(a, top = 3))
            box.addView(words, Ui.share(a, 1f, start = 12))
            val chip = Ui.text(a, "", 14f, R.color.bg).apply {
                typeface = Ui.semi(a)
                setPadding(Ui.dp(a, 10), Ui.dp(a, 3), Ui.dp(a, 10), Ui.dp(a, 3))
            }
            box.addView(chip, Ui.lp(a, Ui.WRAP, start = 8).apply { marginEnd = Ui.dp(a, 12) })
            return Row(box, mark, name, sub, chip)
        }

        override fun onBindViewHolder(h: Row, position: Int) {
            val st = items[position]
            h.box.background = Ui.touch(Ui.block(a, a.getColor(if (st.id == Radio.stationId) R.color.on_air else R.color.panel), 16))
            h.mark.setBackgroundColor(Lcars.color(a, st.color))
            h.name.text = st.name.uppercase()
            h.sub.text = listOf(st.second, "${st.ready} songs", if (st.id == Radio.stationId) "on now" else "", if (st.queued > 0) "${st.queued} being made" else "")
                .filter { it.isNotEmpty() }.joinToString(" · ")
            h.chip.text = Ui.live(st)
            h.chip.background = Ui.block(a, a.getColor(if (st.live) R.color.red else R.color.peach), 10)
            h.box.setOnClickListener { a.openChannel(st.id) }
            h.box.setOnLongClickListener { v -> a.channelActions.menu(v, st); true }
        }
    }
}

/** A row that opens something: a stripe of colour, a condensed name, a line under it. */
private fun entry(a: MainActivity, name: String, sub: String, color: Int, tap: () -> Unit): Pair<View, TextView> {
    val box = Ui.row(a)
    box.minimumHeight = Ui.dp(a, 64)
    box.background = Ui.touch(Ui.block(a, a.getColor(R.color.panel), 16))
    box.setPadding(Ui.dp(a, 14), Ui.dp(a, 8), Ui.dp(a, 14), Ui.dp(a, 8))
    box.addView(View(a).apply { background = Ui.block(a, a.getColor(color), 5) }, Ui.lp(a, 10, 36))
    val words = Ui.col(a)
    val line = Ui.text(a, sub, 12.5f, R.color.muted)
    words.addView(Ui.head(a, name.uppercase(), 20f))
    words.addView(line, Ui.lp(a, top = 3))
    box.addView(words, Ui.share(a, 1f, start = 12))
    box.isFocusable = true
    box.accessibilityDelegate = Ui.AsButton
    box.setOnClickListener { tap() }
    return box to line
}

/** Library: five shelves of songs, and a search over every song's title and words. */
class LibraryPage(private val a: MainActivity) : MainActivity.Page {
    private val shelves = Ui.col(a)
    private val lines = HashMap<Shelf, TextView>()
    private val under = FrameLayout(a)
    private val shelfView: View
    private var results: SongListPage? = null
    private var wait: Runnable? = null
    override val view: LinearLayout = Ui.col(a)

    init {
        view.addView(Ui.search(a, "Search every song: title or words in it") { typed(it) },
            Ui.lp(a, top = 4).apply { marginStart = Ui.dp(a, 14); marginEnd = Ui.dp(a, 14) })
        for (s in Shelf.values()) {
            val (row, line) = entry(a, s.label, s.about, s.color) { a.openShelf(s) }
            lines[s] = line
            shelves.addView(row, Ui.lp(a, bottom = 8))
        }
        shelfView = Ui.scroll(a, shelves)
        under.addView(shelfView)
        view.addView(under, LinearLayout.LayoutParams(Ui.MATCH, 0, 1f))
    }

    private fun typed(q: String) {
        wait?.let { a.main.removeCallbacks(it) }
        wait = null
        if (q.length < 2) {
            results?.close()
            results = null
            if (under.getChildAt(0) !== shelfView) { under.removeAllViews(); under.addView(shelfView) }
            return
        }
        wait = Runnable {
            results?.close()
            results = SongListPage(a, Source.Search(q)).also { under.removeAllViews(); under.addView(it.view) }
        }.also { a.main.postDelayed(it, 450) }
    }

    override fun onStations() {
        val hearted = a.stations.firstOrNull { it.favorites }?.ready
        val all = a.stations.filter { !it.favorites }.sumOf { it.ready }
        if (hearted != null) lines[Shelf.HEARTED]?.text = "$hearted songs you hearted"
        if (all > 0) lines[Shelf.ALL]?.text = "$all on the channels, and the rest"
        a.local({ Downloads.count() }) { n -> lines[Shelf.DOWNLOADED]?.text = if (n == 0) Shelf.DOWNLOADED.about else "$n songs saved on this phone" }
    }

    override fun onRadio() { results?.onRadio() }

    override fun close() {
        wait?.let { a.main.removeCallbacks(it) }
        results?.close()
    }
}

/** More: everything that is not needed every day. */
class MorePage(private val a: MainActivity) : MainActivity.Page {
    private val sleepLine: TextView
    private val hiddenLine: TextView
    override val view: View

    init {
        val list = Ui.col(a)
        fun add(name: String, sub: String, color: Int, tap: () -> Unit): TextView {
            val (row, line) = entry(a, name, sub, color, tap)
            list.addView(row, Ui.lp(a, bottom = 8))
            return line
        }
        add("Queue", "What is lined up, and what is being made right now", R.color.orange) { QueueActivity.open(a) }
        sleepLine = add("Sleep timer", "", R.color.blue) { sleep() }
        add("Car mode", "Big buttons, screen stays on", R.color.green) { a.startActivity(Intent(a, CarActivity::class.java)) }
        hiddenLine = add("Hidden channels", "", R.color.gold) { a.channelActions.hidden() }
        add("Problems", "What went wrong in the last two days", R.color.red) { a.startActivity(Intent(a, ProblemsActivity::class.java)) }
        add("Settings", "Server address, sign in, updates", R.color.lav) { a.openSettings() }
        add("Open on the web", "The full Ten Forward page", R.color.peach) { web() }
        view = Ui.scroll(a, list)
        onRadio()
    }

    override fun onRadio() {
        sleepLine.text = when {
            Radio.stopAfterSong -> "Stops after this song"
            Radio.sleepAt > 0 -> "Stops at " + android.text.format.DateFormat.getTimeFormat(a).format(java.util.Date(Radio.sleepAt))
            else -> "Stop the music after a while"
        }
    }

    override fun onStations() {
        val n = a.stations.count { it.id in Prefs.hidden }
        hiddenLine.text = if (n == 0) "None. Hold a channel to hide it from this phone" else "$n hidden from this phone. Tap to bring back"
    }

    private fun sleep() = a.sheet.menu("Sleep timer", listOf("Stop after this song" to -1, "In 15 minutes" to 15, "In 30 minutes" to 30, "In an hour" to 60, "Off" to 0)
        .map { (label, minutes) -> Sheet.Item(label) { a.service { it.sleep(minutes) } } })

    private fun web() {
        val url = Api.base ?: listOf(Prefs.lanUrl, Prefs.tailUrl).firstOrNull { it.isNotEmpty() } ?: return a.toast("Type in the address under Settings first")
        try {
            a.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(url)))
        } catch (e: Exception) {
            a.toast("There is no browser on this phone to open it with", long = true)
        }
    }
}
