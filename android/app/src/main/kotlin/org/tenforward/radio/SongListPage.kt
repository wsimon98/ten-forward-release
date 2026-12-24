package org.tenforward.radio

import android.view.View
import android.view.ViewGroup
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.TextView
import androidx.recyclerview.widget.ConcatAdapter
import androidx.recyclerview.widget.LinearLayoutManager
import androidx.recyclerview.widget.RecyclerView
import org.tenforward.radio.Ui.oneLine

enum class Shelf(val label: String, val about: String, val color: Int, val none: String) {
    HEARTED("Hearted songs", "Every song you hearted", R.color.red, "Nothing hearted yet. Hold a song and pick Heart it."),
    DOWNLOADED("Downloaded", "Songs saved on this phone", R.color.green, "Nothing saved on this phone yet. Hold a song and pick Download to phone."),
    RECENT("Recently played", "The last 50", R.color.blue, "Nothing played yet."),
    MADE("Songs I made", "Everything you asked for by hand", R.color.orange, "None yet. Make one under Create."),
    ALL("All songs", "Every channel together", R.color.lav, "No songs yet."),
}

/** Where a list of songs comes from. */
sealed class Source {
    abstract val key: Any
    data class Channel(val id: String) : Source() { override val key: Any get() = id }
    data class OfShelf(val shelf: Shelf) : Source() { override val key: Any get() = shelf }
    data class Search(val q: String) : Source() { override val key: Any get() = q }
}

/**
 * One list of songs, wherever it comes from: a channel, a shelf of the library, or a search. Tap a song to play
 * exactly that one; hold it for everything else.
 */
class SongListPage(private val a: MainActivity, private val source: Source) : MainActivity.Page {

    enum class Filter(val label: String) {
        ALL("All"), HEARTED("Hearted"), ORIGINALS("Originals"), COVERS("Covers"), VERSES("New verses");

        fun takes(s: Song): Boolean = when (this) {
            ALL -> true
            HEARTED -> s.liked
            ORIGINALS -> s.kind == Song.Kind.ORIGINAL
            COVERS -> s.kind == Song.Kind.COVER
            VERSES -> s.kind == Song.Kind.VERSES
        }
    }

    val key: Any get() = source.key
    private val channelId: String? = (source as? Source.Channel)?.id
    private fun channel(): Station? = a.station(channelId)
    /** On a live channel nobody picks. Unless this phone has stepped out of Live, and then it can. */
    private fun locked(): Boolean = channel()?.live == true && Prefs.followLive

    private var all: List<Song> = emptyList()
    private var shown: List<Song> = emptyList()
    private var filter = Filter.ALL
    private var find = ""
    private var state = "Looking…"
    private var loaded = false
    private var loading = false
    private var closed = false
    private var wasLocked: Boolean? = null

    private val header = Ui.col(a)
    private val card = Ui.col(a)
    private val colour = Ui.text(a, "", 14f, R.color.bg).apply { typeface = Ui.semi(a); letterSpacing = 0.05f }
    private val wide = a.resources.configuration.orientation == android.content.res.Configuration.ORIENTATION_LANDSCAPE
    private val about = Ui.text(a, "", 13.5f, R.color.bg).apply {
        val few = if (wide) 2 else 3        // some channels describe themselves at length: a tap opens the rest
        maxLines = few
        ellipsize = android.text.TextUtils.TruncateAt.END
        setOnClickListener { maxLines = if (maxLines == few) 40 else few }
    }
    private val live = Ui.button(a, "", R.color.bg, R.color.ink, 16f) { channel()?.let { a.channelActions.setLive(it, !it.live) } }
    private val shuffle = Ui.button(a, "SHUFFLE ALL", R.color.bg, R.color.ink, 16f) { if (locked()) channel()?.let { a.play(it) } else shuffleAll() }
    private val liveNote = Ui.col(a)
    private val chips = Ui.col(a)
    private val chipViews = ArrayList<TextView>()
    private val msg = Ui.text(a, "", 14f, R.color.muted)
    private val retry = Ui.button(a, "RETRY", R.color.orange, R.color.bg) { load() }
    private val rows = Rows()
    override val view: View

    init {
        // the header: a channel's own block, or just the buttons for a shelf
        card.setPadding(Ui.dp(a, 16), Ui.dp(a, 14), Ui.dp(a, 16), Ui.dp(a, 14))
        val buttons = Ui.row(a)
        if (source is Source.Channel) {
            val words = Ui.col(a)
            words.addView(colour)
            words.addView(about, Ui.lp(a, top = 5))
            buttons.addView(live, Ui.share(a, 1f))
            buttons.addView(shuffle, Ui.share(a, 1f, start = 8))
            if (wide) card.addView(Ui.row(a).apply {        // on its side there is width to spare and no height
                addView(words, Ui.share(a, 1f))
                addView(buttons, Ui.share(a, 1f, start = 14))
            }) else {
                card.addView(words)
                card.addView(buttons, Ui.lp(a, top = 10))
            }
            card.setOnLongClickListener { v -> channel()?.let { a.channelActions.menu(v, it) }; true }
            header.addView(card, Ui.lp(a, bottom = 10))
        }

        liveNote.background = Ui.block(a, a.getColor(R.color.panel), 16)
        liveNote.setPadding(Ui.dp(a, 16), Ui.dp(a, 14), Ui.dp(a, 16), Ui.dp(a, 14))
        liveNote.addView(Ui.head(a, "SONGS CAN'T BE PICKED WHILE LIVE IS ON", 19f, R.color.orange))
        liveNote.addView(Ui.text(a, if (wide) "Everyone hears the same song. Turning Live off turns it off for everyone on this channel."
            else "On Live, everyone hears the same song at the same time. Turn it off and the songs show up here for you to pick.", 14f, R.color.muted).apply { setLineSpacing(0f, 1.2f) }, Ui.lp(a, top = 6))
        val off = Ui.col(a)
        off.addView(Ui.button(a, "TURN LIVE OFF TO PICK SONGS", R.color.orange, R.color.bg, 18f, 26, if (wide) 48 else 58) { channel()?.let { a.channelActions.setLive(it, false) } })
        if (!wide) off.addView(Ui.text(a, "Turns it off for everyone on this channel", 12.5f, R.color.muted).apply { gravity = android.view.Gravity.CENTER }, Ui.lp(a, top = 4))
        val alone = Ui.col(a)
        alone.addView(Ui.button(a, "PICK ON THIS PHONE ONLY", R.color.panel3, R.color.ink, 16f, 22, 48) { aloneHere() })
        if (!wide) alone.addView(Ui.text(a, "Live stays on for everyone else", 12.5f, R.color.muted).apply { gravity = android.view.Gravity.CENTER }, Ui.lp(a, top = 4))
        if (wide) liveNote.addView(Ui.row(a).apply { addView(off, Ui.share(a, 1f)); addView(alone, Ui.share(a, 1f, start = 12)) }, Ui.lp(a, top = 8))
        else {
            liveNote.addView(off, Ui.lp(a, top = 14))
            liveNote.addView(alone, Ui.lp(a, top = 12))
        }
        header.addView(liveNote)

        // the chips and a search box over the songs
        val line = FlowRow(a)
        for (f in Filter.values()) {
            if (f == Filter.HEARTED && source == Source.OfShelf(Shelf.HEARTED)) continue
            val b = Ui.button(a, f.label, R.color.panel2, R.color.ink, 15f, 22, 44) { filter = f; draw() }
            b.tag = f
            chipViews.add(b)
            line.addView(b)
        }
        val box = if (source is Source.Search) null else Ui.search(a, "Find a song in this list") { find = it; draw() }
        if (wide && box != null) chips.addView(Ui.row(a).apply {
            addView(line, Ui.share(a, 1.9f))
            addView(box, Ui.share(a, 1f, start = 8))
        }) else {
            chips.addView(line)
            if (box != null) chips.addView(box, Ui.lp(a, top = 8))
        }
        if (source !is Source.Channel) chips.addView(Ui.button(a, "SHUFFLE ALL", R.color.lav, R.color.bg, 16f) { shuffleAll() }, Ui.lp(a, top = 8))
        chips.addView(Ui.text(a, "Tap a song to play it. Hold it for more.", 12.5f, R.color.dim), Ui.lp(a, top = 8))
        header.addView(chips)
        header.addView(msg, Ui.lp(a, top = 8, bottom = 8))
        header.addView(retry, Ui.lp(a, bottom = 8))

        view = RecyclerView(a).apply {
            layoutManager = LinearLayoutManager(a)
            adapter = ConcatAdapter(Only(header), rows)
            itemAnimator = null
            clipToPadding = false
            setPadding(Ui.dp(a, 14), Ui.dp(a, 6), Ui.dp(a, 14), Ui.dp(a, 14))
        }
        a.songActions.onChanged = { s -> all = all.map { if (it.id == s.id) s else it }; draw() }
        a.songActions.onGone = { id -> all = all.filter { it.id != id }; draw() }
        onStations()
    }

    // ---------------------------------------------------------------- getting the songs
    private fun load() {
        if (loading || closed) return
        loading = true
        if (!loaded) state = "Looking…"
        draw()
        if (source == Source.OfShelf(Shelf.DOWNLOADED)) return loadDownloads()
        a.work({ fetch() }, bad = { e -> failed(e) }) { list -> got(list, "") }
    }

    private fun fetch(): List<Song> = when (source) {
        is Source.Channel -> if (source.id == "favorites" || channel()?.favorites == true) hearted() else Api.songs(source.id, 2000)
        is Source.Search -> Api.search(source.q)
        is Source.OfShelf -> when (source.shelf) {
            Shelf.HEARTED -> hearted()
            Shelf.RECENT -> Api.recentlyPlayed()
            Shelf.MADE -> made()
            else -> Api.songs("all", 5000)
        }
    }

    private fun hearted() = Api.favoriteSongs("all", 5000).mapNotNull { Song.from(it) }

    /** Made in the studio, sung from your own lyrics, or asked for by hand. The song itself does not say who asked,
     *  so that part comes from the computer's list of finished work, and the phone remembers what it has seen. */
    private fun made(): List<Song> {
        if (Api.via == "wifi") try {
            Prefs.askedFor = Prefs.askedFor + Api.askedFor()
        } catch (e: Exception) {
            ErrorLog.note("library", "could not ask which songs were made by hand", e)
        }
        val asked = Prefs.askedFor
        return Api.songs("all", 5000).filter { it.id in asked || it.source in setOf("studio", "easy", "revoice") || "your lyrics" in it.tags }
    }

    /** The files on this phone, no computer needed. Then, if it answers, files saved by the older app too. */
    private fun loadDownloads() = a.local({ Downloads.list(a) }) { list ->
        got(list, "")
        a.work({ Downloads.adopt(a, Api.songs("all", 5000)); Downloads.list(a) }, bad = { }) { more -> if (!closed && more.size != all.size) got(more, "") }
    }

    private fun got(list: List<Song>, note: String) {
        loading = false
        if (closed) return
        loaded = true
        all = list
        state = note
        draw()
    }

    /** Out of reach: whatever of this list is on the phone can still be played. */
    private fun failed(e: Exception) {
        loading = false
        if (closed) return
        if (loaded && all.isNotEmpty()) { state = a.why(e); draw(); return }
        a.local({
            val id = channelId
            val kept = when {
                id != null -> Keep.songs(id) + Downloads.list(a).filter { it.stationId == id || (id == "favorites" && it.liked) }
                source == Source.OfShelf(Shelf.HEARTED) -> Keep.favorites("all") + Downloads.list(a).filter { it.liked }
                source == Source.OfShelf(Shelf.ALL) -> Keep.songs("all") + Downloads.list(a)
                else -> emptyList()
            }
            kept.distinctBy { it.id }
        }) { kept ->
            if (closed) return@local
            all = kept
            state = a.why(e) + if (kept.isEmpty()) "" else " These are on this phone."
            draw()
        }
    }

    // ---------------------------------------------------------------- drawing
    override fun onStations() {
        val lock = locked()
        if (lock != wasLocked) {
            wasLocked = lock
            if (!lock) load()
        }
        // the page was opened while the computer was away: now that it has answered, ask for the real list
        else if (!lock && !loaded && !loading && Api.base != null) load()
        draw()
    }

    override fun onRadio() {
        if (locked() != wasLocked) onStations() else rows.notifyDataSetChanged()
    }

    private fun draw() {
        val st = channel()
        val lock = locked()
        if (source is Source.Channel) {
            card.background = Ui.block(a, Lcars.color(a, st?.color ?: "orange"), 20)
            colour.text = listOf(st?.second ?: "", "${st?.ready ?: 0} songs").filter { it.isNotEmpty() }.joinToString(" · ").uppercase()
            about.text = st?.description ?: ""
            about.visibility = if (about.text.isEmpty()) View.GONE else View.VISIBLE
            shuffle.text = if (lock) "PLAY CHANNEL" else "SHUFFLE ALL"
            live.text = if (st?.live == true) "LIVE IS ON" else "LIVE IS OFF"
        }
        liveNote.visibility = if (lock) View.VISIBLE else View.GONE
        chips.visibility = if (lock) View.GONE else View.VISIBLE
        for (b in chipViews) Ui.repaint(b, if (b.tag == filter) R.color.orange else R.color.panel2, if (b.tag == filter) R.color.bg else R.color.ink)

        val words = find.lowercase().split(' ').filter { it.isNotEmpty() }
        shown = if (lock) emptyList() else all.filter { s ->
            filter.takes(s) && words.all { w -> "${s.title} ${s.coverTrack} ${s.coverArtist} ${s.style}".lowercase().contains(w) }
        }
        val text = when {
            lock -> ""
            state.isNotEmpty() -> state
            all.isEmpty() -> when (source) {
                is Source.Channel -> "No songs here yet."
                is Source.Search -> "No song has \"${source.q}\" in it."
                is Source.OfShelf -> source.shelf.none
            }
            shown.isEmpty() -> "None of those in this list."
            filter != Filter.ALL || words.isNotEmpty() || source is Source.Search -> "${shown.size} songs"
            else -> ""
        }
        msg.text = text
        msg.visibility = if (text.isEmpty()) View.GONE else View.VISIBLE
        retry.visibility = if (!lock && !loading && state.isNotEmpty()) View.VISIBLE else View.GONE
        rows.notifyDataSetChanged()
    }

    // ---------------------------------------------------------------- playing
    /** The channel the radio stays on behind a picked song: this list's own, else the one it is already on. */
    private fun home(song: Song): Pair<String?, String?> {
        channel()?.let { return it.id to it.name }
        if (!Radio.stationId.isNullOrEmpty()) return Radio.stationId to Radio.stationName
        return song.stationId.ifEmpty { null } to a.station(song.stationId)?.name
    }

    private fun play(song: Song) {
        val (id, name) = home(song)
        // saved songs go on down the list, so they keep playing with no signal; elsewhere the radio carries on
        if (source == Source.OfShelf(Shelf.DOWNLOADED)) {
            val rest = shown.dropWhile { it.id != song.id }
            a.service { it.playList(rest, id, name) }
        } else a.service { it.playNow(song, id, name) }
    }

    private fun shuffleAll() {
        if (locked()) return a.toast("This channel is Live. Turn Live off first, or pick on this phone only.", long = true)
        if (shown.isEmpty()) return a.toast("There is nothing here to shuffle")
        val mixed = shown.shuffled()
        val (id, name) = home(mixed.first())
        a.service { it.playList(mixed, id, name) }
        a.toast("Shuffling ${mixed.size} songs")
    }

    /** Step this phone out of Live, and leave the channel as it is for everybody else. */
    private fun aloneHere() {
        Prefs.followLive = false
        a.service { it.followLive(false) }
        a.toast("Live channels now play on their own on this phone. The LIVE button in the player rejoins them.", long = true)
        a.onRadio()
    }

    override fun close() {
        closed = true
        a.songActions.onChanged = null
        a.songActions.onGone = null
    }

    // ---------------------------------------------------------------- the rows
    private class Holder(v: View) : RecyclerView.ViewHolder(v)

    /** The header, as the first thing in the list, so it scrolls away with the songs. */
    private class Only(private val header: View) : RecyclerView.Adapter<Holder>() {
        override fun getItemCount() = 1
        override fun onCreateViewHolder(parent: ViewGroup, viewType: Int): Holder {
            (header.parent as? ViewGroup)?.removeView(header)
            val box = FrameLayout(parent.context)
            box.layoutParams = RecyclerView.LayoutParams(Ui.MATCH, Ui.WRAP)
            box.addView(header, FrameLayout.LayoutParams(Ui.MATCH, Ui.WRAP))
            return Holder(box).apply { setIsRecyclable(false) }
        }
        override fun onBindViewHolder(holder: Holder, position: Int) {}
    }

    private inner class Row(val box: LinearLayout, val mark: TextView, val title: TextView, val sub: TextView, val heart: TextView) : RecyclerView.ViewHolder(box)

    private inner class Rows : RecyclerView.Adapter<Row>() {
        override fun getItemCount() = shown.size

        override fun onCreateViewHolder(parent: ViewGroup, viewType: Int): Row {
            val box = Ui.row(a)
            box.minimumHeight = Ui.dp(a, 60)
            box.setPadding(Ui.dp(a, 12), Ui.dp(a, 8), Ui.dp(a, 12), Ui.dp(a, 8))
            box.layoutParams = RecyclerView.LayoutParams(Ui.MATCH, Ui.WRAP).apply { topMargin = Ui.dp(a, 8) }
            val mark = Ui.head(a, "", 16f, R.color.orange).oneLine()
            val title = Ui.text(a, "", 15.5f).oneLine().apply { typeface = android.graphics.Typeface.DEFAULT_BOLD }
            val sub = Ui.text(a, "", 12.5f, R.color.muted).oneLine()
            val heart = Ui.text(a, "HEARTED", 13f, R.color.orange).apply { typeface = Ui.semi(a) }
            val words = Ui.col(a)
            words.addView(title)
            words.addView(sub, Ui.lp(a, top = 2))
            box.addView(mark, Ui.lp(a, 34))
            box.addView(words, Ui.share(a, 1f))
            box.addView(heart, Ui.lp(a, Ui.WRAP, start = 8))
            return Row(box, mark, title, sub, heart)
        }

        override fun onBindViewHolder(h: Row, position: Int) {
            val s = shown[position]
            val on = Radio.song?.id == s.id
            h.box.background = Ui.touch(Ui.block(a, a.getColor(if (on) R.color.on_air else R.color.panel), 14))
            h.mark.text = if (on) "▶" else "${position + 1}"
            h.title.text = s.title
            val by = if (s.kind == Song.Kind.ORIGINAL) "" else s.coverArtist
            val place = if (channelId != null) "" else a.station(s.stationId)?.name ?: ""
            h.sub.text = listOf(s.kind.label, by, place, s.length()).filter { it.isNotEmpty() }.joinToString(" · ")
            h.heart.visibility = if (s.liked) View.VISIBLE else View.GONE
            h.box.setOnClickListener { play(s) }
            h.box.setOnLongClickListener { v -> a.songActions.menu(v, s) { play(s) }; true }
        }
    }
}

/** Chips in a row that wraps onto the next line when it runs out of room. */
class FlowRow(c: android.content.Context) : ViewGroup(c) {
    private val gap = Ui.dp(c, 6)

    private fun place(width: Int, put: ((View, Int, Int) -> Unit)?): Int {
        var x = 0
        var y = 0
        var tall = 0
        for (i in 0 until childCount) {
            val v = getChildAt(i)
            if (v.visibility == View.GONE) continue
            if (x > 0 && x + v.measuredWidth > width) { x = 0; y += tall + gap; tall = 0 }
            put?.invoke(v, x, y)
            x += v.measuredWidth + gap
            tall = maxOf(tall, v.measuredHeight)
        }
        return y + tall
    }

    override fun onMeasure(w: Int, h: Int) {
        val width = MeasureSpec.getSize(w)
        for (i in 0 until childCount) getChildAt(i).measure(MeasureSpec.makeMeasureSpec(width, MeasureSpec.AT_MOST), MeasureSpec.UNSPECIFIED)
        setMeasuredDimension(width, place(width, null))
    }

    override fun onLayout(changed: Boolean, l: Int, t: Int, r: Int, b: Int) {
        place(r - l) { v, x, y -> v.layout(x, y, x + v.measuredWidth, y + v.measuredHeight) }
    }
}
