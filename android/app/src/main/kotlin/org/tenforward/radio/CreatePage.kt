package org.tenforward.radio

import android.app.AlertDialog
import android.content.Intent
import android.os.Bundle
import android.view.View
import android.view.ViewGroup
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.TextView
import org.json.JSONArray
import org.json.JSONObject

/** Create: a song, a channel, or a tune you hum. All three stay as you left them while you look elsewhere. */
class CreatePage(private val a: MainActivity) : MainActivity.Page {
    private enum class Maker(val label: String) { SONG("Song"), CHANNEL("Channel"), HUM("Hum") }

    private var maker = Maker.SONG
    private val chips = ArrayList<TextView>()
    private val under = FrameLayout(a)
    private var song: MakeSongPanel? = null
    private var form: ChannelForm? = null
    var hum: HumPanel? = null
        private set
    override val view: LinearLayout = Ui.col(a)

    init {
        val row = Ui.row(a)
        Maker.values().forEachIndexed { i, m ->
            val b = Ui.button(a, m.label, R.color.panel2, R.color.ink, 17f, 24) { pick(m) }
            chips.add(b)
            row.addView(b, Ui.share(a, 1f, start = if (i > 0) 6 else 0))
        }
        view.addView(row, Ui.lp(a, top = 6).apply { marginStart = Ui.dp(a, 14); marginEnd = Ui.dp(a, 14) })
        view.addView(under, LinearLayout.LayoutParams(Ui.MATCH, 0, 1f))
        pick(maker)
    }

    private fun pick(m: Maker) {
        if (m != Maker.HUM) hum?.leave()
        a.hideKeyboard()
        maker = m
        chips.forEachIndexed { i, b -> Ui.repaint(b, if (i == m.ordinal) R.color.orange else R.color.panel2, if (i == m.ordinal) R.color.bg else R.color.ink, 24) }
        val v = when (m) {
            Maker.SONG -> (song ?: MakeSongPanel(a).also { song = it }).view
            Maker.CHANNEL -> (form ?: ChannelForm(a).also { form = it }).view
            Maker.HUM -> (hum ?: HumPanel(a).also { hum = it }).also { it.shown() }.view
        }
        if (under.getChildAt(0) !== v) {
            under.removeAllViews()
            (v.parent as? ViewGroup)?.removeView(v)
            under.addView(v, FrameLayout.LayoutParams(Ui.MATCH, Ui.MATCH))
        }
    }

    fun songFor(id: String?) {
        pick(Maker.SONG)
        if (id != null) song?.songFor(id)
    }

    /** The page went out of sight. */
    fun leave() { hum?.leave() }

    override fun onStations() { song?.stations(a.stations) }

    fun save(out: Bundle) {
        val b = Bundle()
        b.putString("maker", maker.name)
        song?.save(b)
        form?.save(b)
        out.putBundle(MainActivity.FORMS, b)
    }

    fun restore(b: Bundle) {
        if (b.containsKey("song_kind")) song?.restore(b)
        if (b.containsKey("ch_name")) form = ChannelForm(a).also { it.restore(b) }
        Maker.values().firstOrNull { it.name == b.getString("maker") }?.let { pick(it) }
    }

    override fun close() {
        song?.close()
        hum?.close()
    }
}

/**
 * A new channel from a few words. The computer's own channel writer turns the sound and rules into a whole channel,
 * the names, the mix, the keywords and the writer picked here go on top, and it is only made once you say so.
 */
class ChannelForm(private val a: MainActivity) {
    private val name = Ui.field(a, "Divorced Dad Rock", max = 60)
    private val second = Ui.field(a, "Teal Hour", max = 40)
    private val sound = Ui.field(a, "Post-grunge sung as sad bedroom pop. Never a comedy.", lines = 3, max = 2000)
    private val mix = MixView(a)
    private val keywords = Ui.field(a, "custody weekends, truck payments, her new guy", lines = 2, max = 1000)
    private val writer = Ui.button(a, "", R.color.panel, R.color.ink, 16f, 12) { pickWriter() }
    private val more = Ui.col(a)            // keywords and writer: only shown when the computer knows about them
    private val make = Ui.button(a, "MAKE THE CHANNEL", R.color.orange, R.color.bg, 20f, 28, 56) { build() }
    private val msg = Ui.text(a, "", 14f, R.color.gold)
    private var writers: List<Pair<String, String>> = emptyList()
    private var writerId = ""
    private var busy = false
    val view: View

    init {
        val c = Ui.col(a)
        fun field(label: String, v: View) {
            c.addView(Ui.label(a, label), Ui.lp(a, top = 12))
            c.addView(v, Ui.lp(a, top = 4))
        }
        field("Channel name", name)
        field("Color name, for voice (\"play teal channel\")", second)
        field("Sound and rules: what it sounds like, what it never does", sound)
        c.addView(Ui.label(a, "The mix (totals 100)"), Ui.lp(a, top = 12))
        c.addView(mix, Ui.lp(a, top = 4))
        more.addView(Ui.label(a, "Keywords: topics, words, themes"), Ui.lp(a, top = 12))
        more.addView(keywords, Ui.lp(a, top = 4))
        more.addView(Ui.label(a, "Who writes it"), Ui.lp(a, top = 12))
        more.addView(writer, Ui.lp(a, top = 4))
        more.visibility = View.GONE
        c.addView(more)
        c.addView(make, Ui.lp(a, top = 18))
        c.addView(msg, Ui.lp(a, top = 10))
        c.addView(Ui.button(a, "OPEN THE FULL EDITOR INSTEAD", R.color.panel2, R.color.ink, 15f) { a.startActivity(Intent(a, StationEditActivity::class.java)) }, Ui.lp(a, top = 10))
        view = Ui.scroll(a, c)
        askWriters()
    }

    private fun askWriters() = a.work({ Api.writerModels() }, bad = { }) { list ->
        writers = list
        more.visibility = if (list.isEmpty()) View.GONE else View.VISIBLE
        if (writerId.isEmpty()) writerId = list.firstOrNull { it.first == "local" }?.first ?: list.firstOrNull()?.first ?: ""
        drawWriter()
    }

    private fun drawWriter() { writer.text = writers.firstOrNull { it.first == writerId }?.second ?: "Local uncensored" }

    private fun pickWriter() {
        AlertDialog.Builder(a, android.R.style.Theme_Material_Dialog_Alert)
            .setTitle("Who writes it")
            .setItems(writers.map { it.second }.toTypedArray()) { _, i -> writerId = writers[i].first; drawWriter() }
            .show()
    }

    private fun build() {
        if (busy) return
        val main = name.text.toString().trim()
        val rules = sound.text.toString().trim()
        if (main.isEmpty()) { msg.text = "A name first."; name.requestFocus(); return }
        if (rules.length < 8) { msg.text = "Say a sentence about how it should sound."; sound.requestFocus(); return }
        if (writers.isEmpty()) askWriters()
        a.hideKeyboard()
        busy = true
        make.alpha = 0.4f
        msg.text = "Writing the channel. Half a minute or so."
        val ask = mix.mix.put(JSONObject().put("text", "$main. $rules"))
        a.work({ Api.quickStation(ask) }, bad = { ready(a.why(it)) }) { answer ->
            ready("")
            val st = answer.optJSONObject("station")
            if (st == null) { msg.text = "Nothing came back. Try again."; return@work }
            // covers need something to cover; with no acts named the computer says so in its notes and makes it all original
            val can = answer.optJSONObject("mix")?.optBoolean("covers_ok", true) ?: true
            val shares = if (can) mix.mix else Mix(0, 0)
            confirm(answer, lay(st, main, shares), shares)
        }
    }

    private fun ready(text: String) {
        busy = false
        make.alpha = 1f
        msg.text = text
    }

    /** What the writer drafted, with what was chosen on this form laid over it. */
    private fun lay(st: JSONObject, main: String, shares: Mix): JSONObject {
        val colour = second.text.toString().trim()
        st.remove("id")         // the computer names its folder after what the person typed
        Names.put(st, main, colour, Names.convention(a.stations))
        colour.lowercase().split(' ').firstOrNull { it in Names.COLOURS }?.let { st.put("color", it) }
        shares.put(st)
        if (writers.isNotEmpty()) {
            val words = keywords.text.toString().split(',', '\n').map { it.trim() }.filter { it.isNotEmpty() }
            if (words.isNotEmpty()) st.put("custom_topics", JSONArray(words))
            st.put("writer_model", writerId)
        }
        return st
    }

    private fun confirm(answer: JSONObject, st: JSONObject, shares: Mix) {
        val sounds = st.optJSONArray("style_prompts")
        val notes = answer.optJSONArray("notes")
        val text = StringBuilder(st.optString("description"))
        if (sounds != null && sounds.length() > 0) text.append("\n\nSounds like:\n").append((0 until minOf(3, sounds.length())).joinToString("\n") { "• " + sounds.optString(it) })
            .append(if (sounds.length() > 3) "\n…and ${sounds.length() - 3} more" else "")
        text.append("\n\n").append(shares.line())
        if (notes != null) for (i in 0 until notes.length()) text.append("\n").append(notes.optString(i))
        AlertDialog.Builder(a, android.R.style.Theme_Material_Dialog_Alert)
            .setTitle(name.text.toString().trim())
            .setMessage(text)
            .setPositiveButton("Make it") { _, _ -> save(st) }
            .setNeutralButton("Change it first") { _, _ ->
                a.startActivity(Intent(a, StationEditActivity::class.java).putExtra(StationEditActivity.EXTRA_DRAFT, answer.put("station", st).toString()))
            }
            .setNegativeButton("Cancel", null)
            .show()
    }

    private fun save(st: JSONObject) {
        busy = true
        msg.text = "Making it…"
        a.work({ Api.saveStation(st) }, bad = { ready(a.why(it)) }) { made ->
            ready("${made.name} is made. It fills itself with its first songs now; you get a notification when it is ready.")
            for (f in listOf(name, second, sound, keywords)) f.setText("")
            mix.set(Mix(0, 0))
            a.refresh()
        }
    }

    fun save(b: Bundle) {
        b.putString("ch_name", name.text.toString())
        b.putString("ch_second", second.text.toString())
        b.putString("ch_sound", sound.text.toString())
        b.putString("ch_keywords", keywords.text.toString())
        b.putString("ch_writer", writerId)
        b.putInt("ch_covers", mix.mix.covers)
        b.putInt("ch_verses", mix.mix.verses)
    }

    fun restore(b: Bundle) {
        name.setText(b.getString("ch_name"))
        second.setText(b.getString("ch_second"))
        sound.setText(b.getString("ch_sound"))
        keywords.setText(b.getString("ch_keywords"))
        writerId = b.getString("ch_writer") ?: ""
        mix.set(Mix(b.getInt("ch_covers"), b.getInt("ch_verses")))
        drawWriter()
    }
}
