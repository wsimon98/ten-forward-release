package org.tenforward.radio

import android.app.AlertDialog
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.text.Editable
import android.text.TextWatcher
import android.view.View
import android.widget.EditText
import android.widget.TextView
import android.widget.Toast
import org.json.JSONObject
import java.util.concurrent.Executors

/**
 * Make a song (server 1.12): one song now, on the channel you pick.
 *
 *   words  MY LYRICS (sung as written) or WRITE THEM FOR ME (the channel's own writer; PREVIEW LYRICS fetches them
 *          first so they can be read and changed, and then they go up as your lyrics)
 *   sound  the prompt the channel would randomly use for this song, typed into the box; change it freely.
 *          NEW RANDOM rolls another, USE AS-IS puts the channel's back after an edit
 *   singer any / male / female
 *
 * Every call runs on `io`; anything that comes back after the screen has gone is dropped (see alive()).
 */
class MakeSongPanel(private val a: MainActivity) {
    val view: View = a.layoutInflater.inflate(R.layout.panel_make_song, null)


    companion object {
        private const val OFFLINE = "Cannot reach 10FWD. Is the computer on? Check the addresses under More, Settings."

        /** Favorites only holds hearted songs: the server refuses to make one there (409). */
        fun canMake(st: Station): Boolean = !st.favorites && st.id != "all"
    }

    private val io = Executors.newSingleThreadExecutor()
    private val main = Handler(Looper.getMainLooper())

    private lateinit var btnChannel: TextView
    private lateinit var btnKind: TextView
    private lateinit var panelReal: View
    private lateinit var panelSound: View
    private lateinit var fReal: EditText
    private lateinit var btnFind: TextView
    private lateinit var realPick: TextView
    private lateinit var panelMine: View
    private lateinit var panelWrite: View
    private lateinit var fLyrics: EditText
    private lateinit var fTitle: EditText
    private lateinit var fTopic: EditText
    private lateinit var btnPreview: TextView
    private lateinit var fPreview: EditText
    private lateinit var btnDropPreview: TextView
    private lateinit var fStyle: EditText
    private lateinit var styleHint: TextView
    private lateinit var btnReroll: TextView
    private lateinit var btnAsIs: TextView
    private lateinit var btnAny: TextView
    private lateinit var btnMale: TextView
    private lateinit var btnFemale: TextView
    private lateinit var btnMake: TextView
    private lateinit var busy: View
    private lateinit var busyText: TextView
    private lateinit var msg: TextView
    private lateinit var done: View

    private var channels: List<Station> = emptyList()
    private var channel: Station? = null
    private var wantId: String = ""
    private enum class Kind(val label: String) {
        ORIGINAL("Original, written new"), COVER("Full cover of a real song"), VERSES("Real chorus, new verses"), OWN("My own lyrics")
    }
    private var kind = Kind.ORIGINAL
    private val mine: Boolean get() = kind == Kind.OWN
    private var real: Api.RealSong? = null  // the song to cover, picked from a search
    private var singer: String? = null      // null = any
    private var assigned: String = ""       // the sound the channel gave, for USE AS-IS
    private var previewTitle: String = ""
    private var working = false
    private var planTicket = 0              // only the newest sound plan may fill the box
    private var settingStyle = false

    init {
        btnChannel = view.findViewById(R.id.btn_channel)
        btnKind = view.findViewById(R.id.btn_kind)
        panelReal = view.findViewById(R.id.panel_real)
        panelSound = view.findViewById(R.id.panel_sound)
        fReal = view.findViewById(R.id.f_real)
        btnFind = view.findViewById(R.id.btn_find)
        realPick = view.findViewById(R.id.real_pick)
        panelMine = view.findViewById(R.id.panel_mine)
        panelWrite = view.findViewById(R.id.panel_write)
        fLyrics = view.findViewById(R.id.f_lyrics)
        fTitle = view.findViewById(R.id.f_title)
        fTopic = view.findViewById(R.id.f_topic)
        btnPreview = view.findViewById(R.id.btn_preview)
        fPreview = view.findViewById(R.id.f_preview)
        btnDropPreview = view.findViewById(R.id.btn_drop_preview)
        fStyle = view.findViewById(R.id.f_style)
        styleHint = view.findViewById(R.id.style_hint)
        btnReroll = view.findViewById(R.id.btn_reroll)
        btnAsIs = view.findViewById(R.id.btn_asis)
        btnAny = view.findViewById(R.id.btn_any)
        btnMale = view.findViewById(R.id.btn_male)
        btnFemale = view.findViewById(R.id.btn_female)
        btnMake = view.findViewById(R.id.btn_make)
        busy = view.findViewById(R.id.busy)
        busyText = view.findViewById(R.id.busy_text)
        msg = view.findViewById(R.id.msg)
        done = view.findViewById(R.id.done)

        wantId = Radio.stationId ?: Prefs.lastStation

        btnChannel.setOnClickListener { pickChannel() }
        btnKind.setOnClickListener { pickKind() }
        btnFind.setOnClickListener { findSong() }
        btnPreview.setOnClickListener { preview() }
        btnDropPreview.setOnClickListener {
            fPreview.setText("")
            previewTitle = ""
            drawPreview()
        }
        btnReroll.setOnClickListener { planSound() }
        btnAsIs.setOnClickListener {
            if (assigned.isEmpty()) planSound()
            else {
                setStyle(assigned)
                Toast.makeText(a, "The channel's sound, as it gave it", Toast.LENGTH_SHORT).show()
            }
        }
        btnAny.setOnClickListener { pickSinger(null) }
        btnMale.setOnClickListener { pickSinger("male") }
        btnFemale.setOnClickListener { pickSinger("female") }
        btnMake.setOnClickListener { make() }
        view.findViewById<View>(R.id.btn_see).setOnClickListener { QueueActivity.open(a) }
        fStyle.addTextChangedListener(object : TextWatcher {
            override fun beforeTextChanged(s: CharSequence?, start: Int, count: Int, after: Int) {}
            override fun onTextChanged(s: CharSequence?, start: Int, before: Int, count: Int) {}
            override fun afterTextChanged(s: Editable?) { if (!settingStyle) drawStyleHint() }
        })

        drawMode()
        drawSinger()
        drawPreview()
        drawStyleHint()
        // the channels as last seen, so the picker works before the computer answers
        showChannels(Keep.stations(), planIfEmpty = false)
        loadChannels()
    }

    /** The channel list came in again. */
    fun stations(list: List<Station>) = showChannels(list, planIfEmpty = channels.isEmpty())

    /** Make a song for this channel: from press and hold on it. */
    fun songFor(id: String) {
        val st = channels.firstOrNull { it.id == id }
        if (st == null) { wantId = id; channel = null; return }
        if (st.id == channel?.id) return
        channel = st
        drawChannel()
        planSound()
    }

    fun save(out: Bundle) {
        out.putString("song_channel", channel?.id ?: wantId)
        out.putString("song_kind", kind.name)
        singer?.let { out.putString("song_singer", it) }
        out.putString("song_assigned", assigned)
        out.putString("song_preview_title", previewTitle)
        for ((k, f) in fields()) out.putString("song_$k", f.text.toString())
    }

    fun restore(b: Bundle) {
        wantId = b.getString("song_channel") ?: wantId
        channel = null
        kind = Kind.values().firstOrNull { it.name == b.getString("song_kind") } ?: Kind.ORIGINAL
        singer = b.getString("song_singer")
        assigned = b.getString("song_assigned") ?: ""
        previewTitle = b.getString("song_preview_title") ?: ""
        settingStyle = true
        for ((k, f) in fields()) b.getString("song_$k")?.let { f.setText(it) }
        settingStyle = false
        drawMode()
        drawSinger()
        drawPreview()
        drawStyleHint()
        showChannels(Keep.stations(), planIfEmpty = false)
    }

    private fun fields() = listOf("lyrics" to fLyrics, "title" to fTitle, "topic" to fTopic, "preview" to fPreview, "style" to fStyle, "real" to fReal)

    fun close() {
        main.removeCallbacksAndMessages(null)
        io.shutdown()
    }

    private fun alive(): Boolean = a.alive()

    private fun post(block: () -> Unit) {
        main.post { if (alive()) block() }
    }

    // ------------------------------------------------------------------ channels
    private fun loadChannels() {
        io.execute {
            try {
                if (Api.base == null && Api.resolve(true) == null) throw Api.Unreachable()
                val sts = Api.stations()
                post { showChannels(sts, planIfEmpty = true) }
            } catch (e: Exception) {
                post {
                    if (channels.isEmpty()) btnChannel.text = "No channels yet"
                    msg.text = why(e)
                }
            }
        }
    }

    private fun showChannels(all: List<Station>, planIfEmpty: Boolean) {
        val keep = channel?.id ?: wantId
        val able = all.filter { canMake(it) }
        val hidden = Prefs.hidden
        val list = able.filter { it.id !in hidden || it.id == keep }.ifEmpty { able }
        if (list.isEmpty()) return
        channels = list
        val pick = list.firstOrNull { it.id == keep } ?: list.first()
        val changed = channel?.id != pick.id
        channel = pick
        drawChannel()
        // fill the sound box from the channel, but never over something typed by hand
        val now = fStyle.text.toString().trim()
        if (planIfEmpty && (now.isEmpty() || (changed && now == assigned.trim()))) planSound()
    }

    private fun drawChannel() {
        val st = channel ?: return
        btnChannel.text = st.name + if (st.second.isEmpty()) "" else " (${st.second})"
        btnChannel.setTextColor(Lcars.color(a, st.color))
    }

    private fun pickChannel() {
        if (channels.isEmpty()) {
            loadChannels()
            Toast.makeText(a, "Still asking for the channels", Toast.LENGTH_SHORT).show()
            return
        }
        val names = channels.map { it.name + if (it.second.isEmpty()) "" else " (${it.second})" }.toTypedArray()
        val at = channels.indexOfFirst { it.id == channel?.id }
        AlertDialog.Builder(a, android.R.style.Theme_Material_Dialog_Alert)
            .setTitle("Which channel?")
            .setSingleChoiceItems(names, at) { d, which ->
                d.dismiss()
                val st = channels.getOrNull(which) ?: return@setSingleChoiceItems
                if (st.id != channel?.id) {
                    channel = st
                    drawChannel()
                    planSound()      // every channel has its own sounds
                }
            }
            .setNegativeButton("Cancel", null)
            .show()
    }

    // ------------------------------------------------------------------ words
    private fun drawMode() {
        btnKind.text = kind.label
        val covering = kind == Kind.COVER || kind == Kind.VERSES
        panelMine.visibility = if (mine) View.VISIBLE else View.GONE
        panelWrite.visibility = if (kind == Kind.ORIGINAL) View.VISIBLE else View.GONE
        panelReal.visibility = if (covering) View.VISIBLE else View.GONE
        panelSound.visibility = if (covering) View.GONE else View.VISIBLE      // a cover is sung in one of the channel's own sounds
        drawReal()
    }

    private fun drawReal() {
        val r = real
        realPick.text = if (r == null) "Look the song up, then pick it from the list." else "${r.track} by ${r.artist}" + (if (r.album.isNotEmpty()) "\n${r.album}" else "")
        realPick.setTextColor(a.getColor(if (r == null) R.color.muted else R.color.orange))
    }

    private fun pickKind() {
        AlertDialog.Builder(a, android.R.style.Theme_Material_Dialog_Alert)
            .setTitle("Kind of song")
            .setSingleChoiceItems(Kind.values().map { it.label }.toTypedArray(), kind.ordinal) { d, which ->
                d.dismiss()
                kind = Kind.values()[which]
                msg.text = ""
                drawMode()
            }
            .setNegativeButton("Cancel", null)
            .show()
    }

    private fun findSong() {
        val q = fReal.text.toString().trim()
        if (q.length < 2) { msg.text = "Type the song or the artist first."; return }
        if (working) return
        a.hideKeyboard()
        setBusy("Looking it up…")
        io.execute {
            try {
                if (Api.base == null && Api.resolve(true) == null) throw Api.Unreachable()
                val found = Api.findRealSongs(q)
                post {
                    setBusy(null)
                    if (found.isEmpty()) { msg.text = "Nothing found for \"$q\"."; return@post }
                    AlertDialog.Builder(a, android.R.style.Theme_Material_Dialog_Alert)
                        .setTitle("Which one?")
                        .setItems(found.map { "${it.track}\n${it.artist}" + (if (it.album.isNotEmpty()) " · ${it.album}" else "") }.toTypedArray()) { _, which ->
                            real = found[which]
                            drawReal()
                        }
                        .setNegativeButton("Cancel", null)
                        .show()
                }
            } catch (e: Exception) {
                post { setBusy(null); msg.text = why(e) }
            }
        }
    }

    private fun drawPreview() {
        val has = fPreview.text?.isNotBlank() == true
        fPreview.visibility = if (has) View.VISIBLE else View.GONE
        btnDropPreview.visibility = if (has) View.VISIBLE else View.GONE
        btnPreview.text = if (has) "WRITE DIFFERENT ONES" else "PREVIEW LYRICS"
    }

    private fun preview() {
        val st = channel ?: return noChannel()
        if (working) return
        val topic = fTopic.text.toString().trim()
        val sound = fStyle.text.toString().trim()
        val who = singer
        setBusy("The channel is writing the words. This takes a few minutes; leave the screen on.")
        io.execute {
            try {
                if (Api.base == null && Api.resolve(true) == null) throw Api.Unreachable()
                val j = Api.plan(st.id, who, lyrics = true, topic = topic, style = sound)
                post {
                    setBusy(null)
                    val words = j.optString("lyrics")
                    if (words.isBlank()) {
                        msg.text = "The channel wrote nothing this time. Try again."
                    } else {
                        fPreview.setText(words)
                        previewTitle = j.optString("title")
                        msg.text = (if (previewTitle.isNotEmpty()) "\"$previewTitle\" — " else "") +
                            (if (j.optBoolean("locked")) "this channel only sings its locked lyrics, put together a new way. " else "") +
                            "Change anything you like, then MAKE THE SONG."
                        if (sound.isEmpty()) setStyle(j.optString("style"), assignedToo = true)
                    }
                    drawPreview()
                }
            } catch (e: Exception) {
                post { setBusy(null); msg.text = why(e) }
            }
        }
    }

    // ------------------------------------------------------------------ sound and singer
    private fun setStyle(text: String, assignedToo: Boolean = false) {
        if (assignedToo) assigned = text
        settingStyle = true
        fStyle.setText(text)
        settingStyle = false
        drawStyleHint()
    }

    private fun drawStyleHint() {
        val now = fStyle.text.toString().trim()
        styleHint.text = when {
            now.isEmpty() -> "Empty: the channel picks its own sound when the song is made."
            assigned.isNotEmpty() && now == assigned.trim() -> "The channel's sound for this song. Change it to make it yours."
            else -> "Your own sound: sung exactly as typed" + (if (singer != null) " (the singer you picked is written in if it names no voice)." else ".")
        }
    }

    /** The sound the channel would randomly use now (quick: no words are written). */
    private fun planSound() {
        val st = channel ?: return noChannel()
        val ticket = ++planTicket
        val who = singer
        styleHint.text = "Asking the channel for a sound…"
        io.execute {
            try {
                if (Api.base == null && Api.resolve(true) == null) throw Api.Unreachable()
                val j = Api.plan(st.id, who, lyrics = false)
                post {
                    if (ticket != planTicket) return@post
                    setStyle(j.optString("style"), assignedToo = true)
                }
            } catch (e: Exception) {
                post {
                    if (ticket != planTicket) return@post
                    drawStyleHint()
                    msg.text = "Could not get the channel's sound: " + why(e)
                }
            }
        }
    }

    private fun pickSinger(who: String?) {
        if (singer == who) return
        singer = who
        drawSinger()
        // the channel's own prompt is rolled again for that voice; a prompt typed by hand is left alone
        val now = fStyle.text.toString().trim()
        if (now.isEmpty() || now == assigned.trim()) planSound() else drawStyleHint()
    }

    private fun drawSinger() {
        for ((b, v) in listOf(btnAny to null, btnMale to "male", btnFemale to "female")) {
            b.alpha = if (singer == v) 1f else 0.45f
        }
        btnAny.text = if (singer == null) "● ANY" else "ANY"
        btnMale.text = if (singer == "male") "● MALE" else "MALE"
        btnFemale.text = if (singer == "female") "● FEMALE" else "FEMALE"
    }

    // ------------------------------------------------------------------ send
    private fun make() {
        val st = channel ?: return noChannel()
        if (working) return
        a.hideKeyboard()
        if (kind == Kind.COVER || kind == Kind.VERSES) return makeCover(st)
        val body = JSONObject()
        val writing: Boolean
        if (mine) {
            val words = fLyrics.text.toString().trim()
            if (words.isEmpty()) {
                msg.text = "Type or paste your lyrics first, or pick another kind of song."
                fLyrics.requestFocus()
                return
            }
            body.put("lyrics", words)
            fTitle.text.toString().trim().takeIf { it.isNotEmpty() }?.let { body.put("title", it) }
            writing = false
        } else {
            val words = fPreview.text.toString().trim()
            if (words.isNotEmpty()) {
                body.put("lyrics", words)          // previewed (and maybe changed): sung as his lyrics now
                if (previewTitle.isNotEmpty()) body.put("title", previewTitle)
                writing = false
            } else {
                body.put("write", true)
                fTopic.text.toString().trim().takeIf { it.isNotEmpty() }?.let { body.put("topic", it) }
                writing = true
            }
        }
        fStyle.text.toString().trim().takeIf { it.isNotEmpty() }?.let { body.put("style", it) }
        singer?.let { body.put("singer", it) }
        done.visibility = View.GONE
        setBusy(if (writing) "The channel is writing the words, then the song goes in the line. A few minutes; leave the screen on."
                else "Sending it to the line…")
        io.execute {
            try {
                if (Api.base == null && Api.resolve(true) == null) throw Api.Unreachable()
                val j = Api.makeSong(st.id, body)
                post {
                    setBusy(null)
                    msg.text = ""
                    showDone(st, j)
                    Toast.makeText(a, "Queued on ${st.name}", Toast.LENGTH_LONG).show()
                }
            } catch (e: Exception) {
                post { setBusy(null); msg.text = why(e) }
            }
        }
    }

    private fun makeCover(st: Station) {
        val r = real
        if (r == null) { msg.text = "Look the song up first."; return }
        val verses = kind == Kind.VERSES
        done.visibility = View.GONE
        setBusy(if (verses) "The writer is putting new verses around that chorus. A few minutes; leave the screen on." else "Sending it to the line…")
        io.execute {
            try {
                if (Api.base == null && Api.resolve(true) == null) throw Api.Unreachable()
                val j = Api.coverSong(st.id, r.id, verses)
                post {
                    setBusy(null)
                    if (j.optString("title").isEmpty()) j.put("title", r.track)
                    showDone(st, j)
                }
            } catch (e: Exception) {
                post { setBusy(null); msg.text = why(e) }
            }
        }
    }

    private fun showDone(st: Station, j: JSONObject) {
        val title = j.optString("title").ifEmpty { "Your song" }
        val ahead = j.optJSONArray("jobs")?.length() ?: 1
        view.findViewById<TextView>(R.id.done_head).text = if (ahead > 1) "QUEUED · $ahead SONGS" else "QUEUED"
        view.findViewById<TextView>(R.id.done_title).text = title
        view.findViewById<TextView>(R.id.done_sub).text =
            "On ${st.name}. It is made next (a few minutes) and then plays on that channel." + j.optString("style").let { if (it.isEmpty()) "" else "\nSound: $it" }
        done.visibility = View.VISIBLE
        val scroll = view as android.widget.ScrollView
        scroll.post { scroll.smoothScrollTo(0, done.bottom) }
    }

    // ------------------------------------------------------------------ small things
    private fun setBusy(text: String?) {
        working = text != null
        busy.visibility = if (working) View.VISIBLE else View.GONE
        busyText.text = text ?: ""
        for (b in listOf(btnMake, btnPreview, btnChannel, btnKind, btnFind)) b.isEnabled = !working
        btnMake.alpha = if (working) 0.4f else 1f
        btnPreview.alpha = if (working) 0.4f else 1f
        if (working) msg.text = ""
    }

    private fun noChannel() {
        msg.text = "Pick a channel first."
    }

    private fun why(e: Exception): String = when (e) {
        is Api.Unreachable -> OFFLINE
        is Api.AuthNeeded -> "Sign in first: More, then Settings."
        is Api.TimedOut -> "10FWD took too long to answer. It may still finish: look in the LINE in a few minutes before trying again."
        else -> e.message?.takeIf { it.isNotBlank() } ?: "Something went wrong."
    }
}
