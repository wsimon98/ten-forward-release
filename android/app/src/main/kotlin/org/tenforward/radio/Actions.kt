package org.tenforward.radio

import android.app.AlertDialog
import android.content.Intent
import android.view.HapticFeedbackConstants
import android.view.View

/** What can be done with a song, from its row, from press and hold, and from the player. */
class SongActions(private val a: Host) {
    /** Called when a song changed or went, so an open list can redraw its row. */
    var onChanged: ((Song) -> Unit)? = null
    var onGone: ((String) -> Unit)? = null

    fun menu(from: View, song: Song, play: () -> Unit) {
        from.performHapticFeedback(HapticFeedbackConstants.LONG_PRESS)
        a.sheet.menu(song.title, listOf(
            Sheet.Item("Play now") { play() },
            Sheet.Item("Play next") { lineUp(song, true) },
            Sheet.Item("Add to queue") { lineUp(song, false) },
            Sheet.Item(if (song.liked) "Remove heart" else "Heart it") { heart(song) },
            Sheet.Item("Download to phone") { a.download(song) },
            Sheet.Item("More like this") { moreLike(song) },
            Sheet.Item("See the lyrics") { lyrics(song) },
            Sheet.Item("Never play again", danger = true) { never(song) },
        ))
    }

    /** The line lives on the computer, so a song lined up here also shows on the web page. */
    private fun lineUp(song: Song, next: Boolean) = a.work({ Api.queueAdd(song.id, next) }) { n ->
        PlaybackService.instance?.requeue()
        a.toast(when {
            Radio.live -> "Lined up. This phone is on a live channel, so it plays once you leave Live."
            next -> "Plays next: ${song.title}"
            else -> "In the queue ($n): ${song.title}"
        }, long = Radio.live)
    }

    fun heart(song: Song) {
        val want = !(if (Radio.song?.id == song.id) Radio.liked else song.liked)
        a.work({ Api.setLiked(song.id, want) }) { liked ->
            PlaybackService.instance?.hearted(song.id, liked)
            onChanged?.invoke(song.copy(liked = liked))
            a.toast(if (liked) "Hearted: it is kept for good" else "Heart removed")
        }
    }

    fun moreLike(song: Song) {
        a.toast("Asking for more like \"${song.title}\"…")
        a.work({ Api.moreLike(song.id) }) { title ->
            a.toast(if (title.isEmpty()) "Another one like it is on its way" else "On its way: $title", long = true)
        }
    }

    fun lyrics(song: Song) = a.work({ Api.lyrics(song.id) }) { words ->
        a.sheet.open(song.title, Ui.text(a, words.ifBlank { "This one has no words." }, 16f).apply {
            setLineSpacing(0f, 1.25f)
            setPadding(Ui.dp(a, 6), 0, Ui.dp(a, 6), Ui.dp(a, 16))
            setTextIsSelectable(true)
        })
    }

    private fun never(song: Song) {
        AlertDialog.Builder(a, android.R.style.Theme_Material_Dialog_Alert)
            .setTitle("Never play \"${song.title}\" again?")
            .setMessage("It goes out of every channel and list, for everybody.")
            .setPositiveButton("Never again") { _, _ ->
                a.work({ Api.ban(song.id) }) {
                    onGone?.invoke(song.id)
                    if (Radio.song?.id == song.id) a.service { it.skip() }
                    a.toast("Gone: ${song.title}")
                }
            }
            .setNegativeButton("Keep it", null)
            .show()
    }
}

/** What can be done with a channel: from press and hold, and from its own page. */
class ChannelActions(private val a: MainActivity) {

    fun menu(from: View, st: Station) {
        from.performHapticFeedback(HapticFeedbackConstants.LONG_PRESS)
        val items = arrayListOf(
            Sheet.Item("Play this channel") { a.play(st) },
            Sheet.Item("See its songs") { a.openChannel(st.id) },
            Sheet.Item(if (st.live) "Turn Live off" else "Turn Live on") { setLive(st, !st.live) },
        )
        if (!st.favorites) items.add(Sheet.Item("Make a song for it") { a.makeSongFor(st.id) })
        items.add(Sheet.Item("Edit channel") { edit(st) })
        if (!st.favorites && !st.instrumental) items.add(Sheet.Item("Change the mix") { mix(st) })
        if (st.id in Prefs.hidden) items.add(Sheet.Item("Show on this phone again") { a.hide(st.id, false) })
        else items.add(Sheet.Item("Hide from this phone") {
            a.hide(st.id, true)
            a.toast("${st.name} is hidden on this phone only. More, Hidden channels brings it back.", long = true)
        })
        a.sheet.menu(st.name, items)
    }

    fun edit(st: Station) = a.startActivity(Intent(a, StationEditActivity::class.java).putExtra(StationEditActivity.EXTRA_STATION, st.raw.toString()))

    /** Live belongs to the channel, not to this phone, so it changes for everybody listening. */
    fun setLive(st: Station, on: Boolean) = a.work({ Api.setLive(st.id, on) }, bad = { a.toast("Live did not change: " + a.why(it), long = true); a.refresh() }) {
        a.changed(st.id, "live", if (on) 1 else 0)
        if (Radio.stationId == st.id) {
            if (on && Prefs.followLive) a.station(st.id)?.let { now -> a.play(now) }
            else if (!on) a.service { it.leftLive(st.id) }
        }
        a.toast(if (on) "Live is on: everyone on ${st.name} hears the same song" else "Live is off for everyone: pick any song on ${st.name}", long = true)
    }

    fun mix(st: Station) {
        val why = Mix.noCovers(st)
        if (why.isNotEmpty()) nothingToCover(st, why) else mixer(st)
    }

    private fun mixer(st: Station) = a.work({ Mix.of(st, if (st.raw.isNull("cover_chance") && !st.raw.has("mix")) Api.defaultCoverShare() else 0.0) }) { now ->
        val v = MixView(a)
        v.set(now)
        val box = Ui.col(a)
        box.setPadding(Ui.dp(a, 6), 0, Ui.dp(a, 6), 0)
        box.addView(Ui.text(a, "How ${st.name}'s new songs are shared out. It always totals 100. Songs already made stay.", 13.5f, R.color.muted))
        box.addView(v, Ui.lp(a, top = 10))
        box.addView(Ui.button(a, "SAVE THE MIX", R.color.orange, R.color.bg, 19f, 28, 56) {
            a.sheet.close()
            if (v.touched) a.work({ Api.setMix(st.id, v.mix) }) { a.refresh(); a.toast("${st.name}: ${v.mix.line()}", long = true) }
        }, Ui.lp(a, top = 14))
        a.sheet.open("The mix", box)
    }

    /** Every channel hidden on this phone, each with a button that brings it back. */
    fun hidden() {
        val list = a.stations.filter { it.id in Prefs.hidden }
        val box = Ui.col(a)
        box.addView(Ui.text(a, if (list.isEmpty()) "Nothing is hidden. Hold a channel and pick Hide from this phone."
            else "Hidden on this phone only. They still play and make songs for everybody else.", 14f, R.color.muted).apply { setPadding(Ui.dp(a, 6), 0, Ui.dp(a, 6), 0) }, Ui.lp(a, bottom = 10))
        for (st in list) {
            val row = Ui.row(a)
            val words = Ui.col(a)
            words.addView(Ui.head(a, st.name.uppercase(), 19f))
            if (st.second.isNotEmpty()) words.addView(Ui.text(a, st.second, 12.5f, R.color.muted), Ui.lp(a, top = 3))
            row.setPadding(Ui.dp(a, 6), 0, 0, 0)
            row.addView(words, Ui.share(a, 1f))
            row.addView(Ui.button(a, "BRING BACK", R.color.orange, R.color.bg) { a.hide(st.id, false); hidden() }
                .apply { contentDescription = "Bring back ${st.name}" }, Ui.lp(a, Ui.WRAP, start = 8))
            box.addView(row, Ui.lp(a, bottom = 10))
        }
        a.sheet.open("Hidden channels", box)
    }

    private fun nothingToCover(st: Station, why: String) {
        val box = Ui.col(a)
        box.setPadding(Ui.dp(a, 6), 0, Ui.dp(a, 6), 0)
        box.addView(Ui.text(a, why, 14.5f, R.color.muted).apply { setLineSpacing(0f, 1.2f) })
        box.addView(Ui.button(a, "EDIT CHANNEL", R.color.orange, R.color.bg, 19f, 28, 56) { a.sheet.close(); edit(st) }, Ui.lp(a, top = 14))
        a.sheet.open("The mix", box)
    }
}
