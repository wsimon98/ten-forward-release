package org.tenforward.radio

import android.app.PendingIntent
import android.content.Intent
import android.os.Handler
import android.os.Looper
import androidx.media3.common.AudioAttributes
import androidx.media3.common.C
import androidx.media3.common.ForwardingPlayer
import androidx.media3.common.MediaItem
import androidx.media3.common.MediaMetadata
import androidx.media3.common.PlaybackException
import androidx.media3.common.Player
import androidx.media3.database.StandaloneDatabaseProvider
import androidx.media3.datasource.DataSpec
import androidx.media3.datasource.DefaultDataSource
import androidx.media3.datasource.DefaultHttpDataSource
import androidx.media3.datasource.cache.CacheDataSource
import androidx.media3.datasource.cache.CacheWriter
import androidx.media3.datasource.cache.LeastRecentlyUsedCacheEvictor
import androidx.media3.datasource.cache.SimpleCache
import androidx.media3.exoplayer.DefaultLoadControl
import androidx.media3.exoplayer.ExoPlayer
import androidx.media3.exoplayer.source.DefaultMediaSourceFactory
import androidx.media3.session.LibraryResult
import androidx.media3.session.MediaLibraryService
import androidx.media3.session.MediaLibraryService.LibraryParams
import androidx.media3.session.MediaLibraryService.MediaLibrarySession
import androidx.media3.session.MediaSession
import androidx.media3.session.SessionError
import com.google.common.collect.ImmutableList
import com.google.common.util.concurrent.Futures
import com.google.common.util.concurrent.ListenableFuture
import com.google.common.util.concurrent.SettableFuture
import java.io.File
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.Executors

/**
 * The radio itself: one ExoPlayer, one media session (that is the lock screen, the notification and
 * Android Auto), and a small loop that asks the server for the next song on the channel you are tuned to.
 *
 * It is a library service (app 1.9.0) so a car can list the channels: the car's screen shows them, a
 * tap tunes the radio exactly as the dial on the phone does, and from then on the car is just another
 * remote for the same player.
 *
 * A live channel (app 1.10.0) is played another way: the computer says which song is on and the moment it
 * started, and this plays that song at that place, so every phone and page on the channel hears the same
 * thing at the same moment. See "a live channel" below.
 */
@androidx.annotation.OptIn(androidx.media3.common.util.UnstableApi::class)
class PlaybackService : MediaLibraryService() {

    companion object {
        @Volatile
        var instance: PlaybackService? = null

        /**
         * Songs already heard, kept on the phone. One instance for the whole process - SimpleCache
         * locks its folder, so a second one over the same directory throws.
         *
         * This is what makes the radio survive a tunnel: a song already pulled down plays from
         * here with no network at all, and a song half pulled down resumes from where it got to
         * instead of starting again.
         */
        private var cacheRef: SimpleCache? = null

        @Synchronized
        fun cache(ctx: android.content.Context): SimpleCache {
            cacheRef?.let { return it }
            val dir = File(ctx.cacheDir, "songs")
            // the 2-argument constructor is deprecated: without an index database SimpleCache has to
            // walk the whole folder on every start, which on 512 MB of songs is not free
            val c = SimpleCache(dir, LeastRecentlyUsedCacheEvictor(CACHE_BYTES), StandaloneDatabaseProvider(ctx))
            cacheRef = c
            return c
        }

        const val CACHE_BYTES = 512L * 1024 * 1024      // about 150 songs at 3.5 MB

        // what the car's browser sees: one folder of channels, each one playable
        private const val ROOT = "root"
        private const val CH = "ch:"
    }

    private lateinit var player: ExoPlayer
    private var session: MediaLibrarySession? = null
    private val pool = Executors.newSingleThreadExecutor()
    // Every background step of the radio runs through here. One that throws is written to Problems
    // instead of killing the app: an uncaught exception on this thread used to take the music down.
    private val io = java.util.concurrent.Executor { r ->
        pool.execute {
            try {
                r.run()
            } catch (e: Exception) {
                ErrorLog.note("radio", "a background step failed: $e", e)
            }
        }
    }
    // The song on now, and whether it has been counted as heard yet.
    private var nowId: String? = null
    private var nowCounted = false
    private val main = Handler(Looper.getMainLooper())
    private val songs = ConcurrentHashMap<String, Song>()   // media id -> song (written on both threads)
    private var markPlayed: Runnable? = null
    private var sleepRun: Runnable? = null
    private var retryRun: Runnable? = null
    @Volatile private var fetching = false
    @Volatile private var retried = false
    // songs in a row that would not play; past a few, stop instead of spinning through the queue
    @Volatile private var failsInARow = 0

    // ---- a live channel. All of this is read and written on the main thread only.
    private var liveId: String? = null          // the live channel being played; null on an ordinary one
    private var liveDenied: String? = null      // a channel the list calls live but the computer says is not
    private var liveSongId: String? = null      // the song the computer said is on
    private var liveStarted = 0.0               // the moment it started, by the computer's clock (seconds)
    private var liveDur = 0.0                   // how long it runs (the file's own length)
    private var liveOff = 0.0                   // the computer's clock minus this phone's (seconds)
    private var liveRtt = Long.MAX_VALUE        // how long the call that gave liveOff took
    private val liveSeen = java.util.ArrayDeque<Pair<Long, Double>>()   // the last few answers: (how long it took, clock difference)
    private var liveAsked = 0L                  // when the computer was last asked (elapsedRealtime)
    private var liveAsking = false
    private var livePaused = false              // paused by a person (or the sleep timer, or headphones pulled)
    private var liveHold = false                // loaded and waiting for its moment (the second of quiet)
    private var liveStartRun: Runnable? = null
    private var liveLead = 0L                   // how far ahead to aim a jump so it lands on time (ms)
    private var liveMeasure = false             // the next look at the clock says how the last jump landed
    private var liveFresh = false               // just joined mid-song: one early jump is allowed to land it
    private var liveSpeed = 1f
    private var liveLogged = 0
    private var liveSound = 0L                  // when a live song was last heard playing
    private var liveWake: android.os.PowerManager.WakeLock? = null
    private lateinit var cached: CacheDataSource.Factory
    private val warm = Executors.newSingleThreadExecutor()
    @Volatile private var warmId: String? = null
    @Volatile private var warmWriter: CacheWriter? = null

    override fun onCreate() {
        super.onCreate()
        Prefs.init(this)
        ErrorLog.init(this)
        Keep.init(this)
        instance = this
        // Everything the player reads goes through the cache on the way past, so a song heard
        // once is on the phone. The buffer is also far deeper than the default ~50 s: in a car
        // the question is not "how smooth is this" but "how long a dead zone can it ride out".
        val http = DefaultHttpDataSource.Factory()
            .setConnectTimeoutMs(8000)
            .setReadTimeoutMs(20000)
            .setAllowCrossProtocolRedirects(true)
        cached = CacheDataSource.Factory()
            .setCache(cache(this))
            // DefaultDataSource, not the bare http one: kept songs play from file:// and the http
            // source cannot open those (ClassCastException, then a skip loop through the shelf)
            .setUpstreamDataSourceFactory(DefaultDataSource.Factory(this, http))
            .setFlags(CacheDataSource.FLAG_IGNORE_CACHE_ON_ERROR)
        player = ExoPlayer.Builder(this)
            .setMediaSourceFactory(DefaultMediaSourceFactory(cached))
            .setLoadControl(
                DefaultLoadControl.Builder()
                    .setBufferDurationsMs(60_000, 600_000, 2_500, 5_000)
                    .build()
            )
            .setAudioAttributes(
                AudioAttributes.Builder()
                    .setContentType(C.AUDIO_CONTENT_TYPE_MUSIC)
                    .setUsage(C.USAGE_MEDIA)
                    .build(),
                true,
            )
            .setHandleAudioBecomingNoisy(true)
            .setWakeMode(C.WAKE_MODE_NETWORK)
            .build()
        player.addListener(object : Player.Listener {
            override fun onMediaItemTransition(mediaItem: MediaItem?, reason: Int) {
                leaving(mediaItem)
                onItemStart(mediaItem)
            }

            override fun onIsPlayingChanged(isPlaying: Boolean) {
                Radio.playing = isPlaying
                Radio.changed()
            }

            override fun onPlayWhenReadyChanged(playWhenReady: Boolean, reason: Int) {
                if (liveId == null) return
                // paused from anywhere (headphones pulled, the sleep timer, another app taking over for good):
                // a live channel stops asking, and rejoins where the channel is when it is played again
                if (!playWhenReady && !liveHold) livePaused = true
                if (playWhenReady && livePaused) {
                    livePaused = false
                    liveKick()
                }
            }

            override fun onPlaybackStateChanged(playbackState: Int) {
                if (playbackState == Player.STATE_ENDED) endOfQueue()
                if (playbackState == Player.STATE_READY) {
                    retried = false
                    failsInARow = 0
                    prefetch()
                }
            }

            override fun onPlayerError(error: PlaybackException) = onError(error)
        })
        val open = PendingIntent.getActivity(
            this, 0, Intent(this, MainActivity::class.java).setFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP),
            PendingIntent.FLAG_IMMUTABLE,
        )
        // The lock screen, the notification, headphones and the car all press Next through the session.
        // They go through skip() like the app's own button, so their skips count too.
        // On a live channel there is no winding and no going back, pause is a person's pause, and play rejoins
        // the channel where it is now.
        val forSession = object : ForwardingPlayer(player) {
            override fun seekToNext() = skip()
            override fun seekToNextMediaItem() = skip()
            override fun seekTo(positionMs: Long) { if (liveId == null) super.seekTo(positionMs) }
            override fun seekTo(mediaItemIndex: Int, positionMs: Long) { if (liveId == null) super.seekTo(mediaItemIndex, positionMs) }
            override fun seekBack() { if (liveId == null) super.seekBack() }
            override fun seekForward() { if (liveId == null) super.seekForward() }
            override fun seekToPrevious() { if (liveId == null) super.seekToPrevious() }
            override fun seekToPreviousMediaItem() { if (liveId == null) super.seekToPreviousMediaItem() }
            override fun seekToDefaultPosition() { if (liveId == null) super.seekToDefaultPosition() }
            override fun play() { if (liveId != null) liveResume() else super.play() }
            override fun pause() {
                if (liveId != null) livePaused = true
                super.pause()
            }
            override fun setPlayWhenReady(playWhenReady: Boolean) { if (playWhenReady) play() else pause() }
        }
        session = MediaLibrarySession.Builder(this, forSession, Library()).setSessionActivity(open).build()
        Watch.begin(this)   // music playing with the screen off is exactly when a channel finishes building
    }

    override fun onGetSession(controllerInfo: MediaSession.ControllerInfo): MediaLibrarySession? = session

    // ---------------------------------------------------------------- the car
    /**
     * Android Auto (or anything else that browses): the channel list, and turning a tapped channel into
     * a song to play. Callbacks arrive on the main thread; anything that waits on the network goes to io.
     */
    private inner class Library : MediaLibrarySession.Callback {

        override fun onGetLibraryRoot(
            session: MediaLibrarySession, browser: MediaSession.ControllerInfo, params: LibraryParams?,
        ): ListenableFuture<LibraryResult<MediaItem>> {
            val root = MediaItem.Builder()
                .setMediaId(ROOT)
                .setMediaMetadata(
                    MediaMetadata.Builder()
                        .setTitle("Channels")
                        .setIsBrowsable(true)
                        .setIsPlayable(false)
                        .setMediaType(MediaMetadata.MEDIA_TYPE_FOLDER_RADIO_STATIONS)
                        .build()
                )
                .build()
            return Futures.immediateFuture(LibraryResult.ofItem(root, params))
        }

        override fun onGetChildren(
            session: MediaLibrarySession, browser: MediaSession.ControllerInfo, parentId: String,
            page: Int, pageSize: Int, params: LibraryParams?,
        ): ListenableFuture<LibraryResult<ImmutableList<MediaItem>>> {
            if (parentId != ROOT) return Futures.immediateFuture(LibraryResult.ofItemList(ImmutableList.of(), params))
            // The channels as last seen answer at once (a car gives up on a slow list); the computer is
            // asked behind it and the car is told if the list changed.
            val kept = Keep.stations()
            if (kept.isNotEmpty()) {
                io.execute {
                    val fresh = try { ensureBase(); Api.stations() } catch (e: Exception) { null }
                    if (fresh != null && fresh.map { it.id to it.name } != kept.map { it.id to it.name }) {
                        Keep.rememberStations(fresh)
                        main.post { this@PlaybackService.session?.notifyChildrenChanged(ROOT, fresh.shown().size, null) }
                    }
                }
                return Futures.immediateFuture(LibraryResult.ofItemList(channelItems(kept.shown()), params))
            }
            val f = SettableFuture.create<LibraryResult<ImmutableList<MediaItem>>>()
            io.execute {
                try {
                    ensureBase()
                    val list = Api.stations()
                    Keep.rememberStations(list)
                    f.set(LibraryResult.ofItemList(channelItems(list.shown()), params))
                } catch (e: Exception) {
                    f.set(LibraryResult.ofError(SessionError.ERROR_IO))
                }
            }
            return f
        }

        override fun onGetItem(
            session: MediaLibrarySession, browser: MediaSession.ControllerInfo, mediaId: String,
        ): ListenableFuture<LibraryResult<MediaItem>> {
            val st = Keep.stations().firstOrNull { CH + it.id == mediaId }
                ?: return Futures.immediateFuture(LibraryResult.ofError(SessionError.ERROR_BAD_VALUE))
            return Futures.immediateFuture(LibraryResult.ofItem(channelItem(st), null))
        }

        /**
         * The car asks to play something. A channel becomes the next song on it (the radio then carries
         * on by itself); "play 10FWD" or "play <channel> on 10FWD" by voice arrives with no id, only the
         * words said, and picks the channel by name or the last one listened to.
         */
        override fun onAddMediaItems(
            mediaSession: MediaSession, controller: MediaSession.ControllerInfo, mediaItems: MutableList<MediaItem>,
        ): ListenableFuture<MutableList<MediaItem>> {
            val first = mediaItems.firstOrNull() ?: return Futures.immediateFuture(mutableListOf())
            val id = first.mediaId
            if (id.startsWith(CH)) return carTune(id.removePrefix(CH))
            if (id.isEmpty()) {
                val said = first.requestMetadata.searchQuery?.trim()?.lowercase().orEmpty()
                val pick = channelFor(said)
                if (pick.isNotEmpty()) return carTune(pick)
            }
            // songs this service built itself (they carry their address): play as they are
            if (mediaItems.all { it.localConfiguration != null }) return Futures.immediateFuture(mediaItems)
            return Futures.immediateFailedFuture(UnsupportedOperationException("not a 10FWD channel"))
        }

        /** Search in the car. Either name finds a channel; the car is told how many, then asks for them. */
        override fun onSearch(
            session: MediaLibrarySession, browser: MediaSession.ControllerInfo, query: String, params: LibraryParams?,
        ): ListenableFuture<LibraryResult<Void>> {
            session.notifySearchResultChanged(browser, query, findChannels(query).size, params)
            return Futures.immediateFuture(LibraryResult.ofVoid(params))
        }

        override fun onGetSearchResult(
            session: MediaLibrarySession, browser: MediaSession.ControllerInfo, query: String,
            page: Int, pageSize: Int, params: LibraryParams?,
        ): ListenableFuture<LibraryResult<ImmutableList<MediaItem>>> {
            val from = page.toLong() * pageSize
            val hits = findChannels(query).drop(from.coerceAtMost(Int.MAX_VALUE.toLong()).toInt()).take(pageSize)
            return Futures.immediateFuture(LibraryResult.ofItemList(channelItems(hits), params))
        }

        /** Play pressed in the car with nothing loaded: carry on with the last channel. */
        override fun onPlaybackResumption(
            mediaSession: MediaSession, controller: MediaSession.ControllerInfo,
        ): ListenableFuture<MediaSession.MediaItemsWithStartPosition> {
            val last = channelFor("")
            if (last.isEmpty()) return Futures.immediateFailedFuture(IllegalStateException("no channel yet"))
            return Futures.transform(
                carTune(last),
                { items -> MediaSession.MediaItemsWithStartPosition(items!!, 0, 0L) },
                java.util.concurrent.Executor { it.run() },
            )
        }
    }

    /** The channel for words said out loud, by either name; the last one listened to when they name none. "" with no channels. */
    internal fun channelFor(said: String): String {
        val all = Keep.stations().shownFirst()
        Names.match(said, all)?.let { return it.id }
        val last = Prefs.lastStation
        // one hidden on this phone does not come on by itself, unless there is nothing else
        return if (last.isNotEmpty() && last !in Prefs.hidden) last else all.firstOrNull()?.id ?: last
    }

    internal fun findChannels(query: String): List<Station> = Names.search(query, Keep.stations().shownFirst(), Prefs.hidden)

    /** A channel was hidden or brought back on this phone: the car's list follows. */
    fun channelsChanged() {
        main.post { session?.notifyChildrenChanged(ROOT, Keep.stations().shown().size, null) }
    }

    private fun channelItems(list: List<Station>): ImmutableList<MediaItem> =
        ImmutableList.copyOf(list.map { channelItem(it) })

    private fun channelItem(st: Station): MediaItem =
        MediaItem.Builder()
            .setMediaId(CH + st.id)
            .setMediaMetadata(
                MediaMetadata.Builder()
                    .setTitle(st.name)
                    .setSubtitle(listOf(st.second, st.description.take(80)).filter { it.isNotEmpty() }.joinToString(" · ").ifEmpty { null })
                    .setIsBrowsable(false)
                    .setIsPlayable(true)
                    .setMediaType(MediaMetadata.MEDIA_TYPE_RADIO_STATION)
                    .build()
            )
            .build()

    /**
     * tune() for the car: the same channel switch, but the song comes back to the session instead of
     * being put on the player here, since the car's own request is what replaces what is playing.
     * The computer first; a kept song of the channel when it cannot be reached.
     */
    private fun carTune(stationId: String): ListenableFuture<MutableList<MediaItem>> {
        val f = SettableFuture.create<MutableList<MediaItem>>()
        cancelRetry()
        clearLineup()
        liveStop()
        val st = Keep.stations().firstOrNull { it.id == stationId }
        val name = st?.name ?: stationId
        val wantLive = st?.live == true && Prefs.followLive
        Radio.stationId = stationId
        Radio.stationName = name
        Radio.status = "Tuning to $name…"
        Prefs.lastStation = stationId
        Radio.changed()
        io.execute {
            try {
                // a live channel: the song that is on, and the car's own play request then joins it where it is
                val now = if (!wantLive) null else try {
                    ensureBase()
                    Api.now(stationId)
                } catch (e: Exception) {
                    null
                }
                val on = now?.song
                if (now != null && on != null) {
                    main.post {
                        liveStop()
                        liveId = stationId
                        Radio.live = true
                        liveClock(now)
                        liveDur = now.duration
                        liveStarted = now.started
                        liveSongId = on.id
                        liveAsked = android.os.SystemClock.elapsedRealtime()
                        songs.clear()
                        Radio.status = ""
                        Radio.changed()
                        f.set(mutableListOf(item(on)))
                        main.postDelayed(liveTick, 1000L)
                    }
                    return@execute
                }
                val song = try {
                    ensureBase()
                    Api.next(stationId)
                } catch (e: Exception) {
                    null
                } ?: Keep.pick(stationId)
                if (song == null) {
                    askForOne(stationId)
                    Radio.status = "Nothing ready on $name yet - making one"
                    Radio.changed()
                    f.setException(IllegalStateException("Nothing ready on $name yet"))
                    return@execute
                }
                songs.clear()
                Radio.status = ""
                Radio.changed()
                f.set(mutableListOf(item(song)))
            } catch (e: Exception) {
                f.setException(e)
            }
        }
        return f
    }

    override fun onTaskRemoved(rootIntent: Intent?) {
        if (!player.isPlaying) stopSelf()
    }

    override fun onDestroy() {
        Watch.end()
        markPlayed?.let { main.removeCallbacks(it) }
        sleepRun?.let { main.removeCallbacks(it) }
        liveStop()
        warm.shutdownNow()
        session?.release()
        session = null
        player.release()
        instance = null
        super.onDestroy()
    }

    // ---------------------------------------------------------------- the dial
    fun tune(station: Station) {
        cancelRetry()   // a dry channel's retry must not fire onto the channel you just moved to
        clearLineup()
        if (station.live && Prefs.followLive) {
            liveDenied = null   // the list is fresh when a person taps it
            liveTune(station.id, station.name)
            return
        }
        onMain { liveStop() }
        Radio.stationId = station.id
        Radio.stationName = station.name
        Radio.status = "Tuning to ${station.name}…"
        Prefs.lastStation = station.id
        Radio.changed()
        // The shelf first when the computer has not answered yet (the app just opened, or the last
        // call failed): a hearted song of this channel starts at once from the phone, and the radio
        // takes over behind it as soon as the computer is reached.
        var shelved: Song? = null
        if (Api.base == null) {
            shelved = Keep.pick(station.id)
            if (shelved != null) {
                songs.clear()
                val item = item(shelved)
                main.post {
                    player.clearMediaItems()
                    player.setMediaItem(item)
                    player.prepare()
                    player.play()
                }
            }
        }
        io.execute {
            try {
                ensureBase()
                if (shelved != null) {
                    // the kept song is playing; the computer is up, so just line the radio up behind it
                    Radio.status = ""
                    Radio.changed()
                    prefetch()
                    return@execute
                }
                val song = Api.next(station.id)
                if (song == null) {
                    // The browser asks the server to make one when a channel is dry; the app never
                    // did, so the client doing nearly all the listening was the one that never fed
                    // the generator. Ask, say so, and come back for it.
                    askForOne(station.id)
                    Radio.status = "Nothing ready on ${station.name} yet - making one"
                    Radio.changed()
                    val r = Runnable { endOfQueue() }
                    retryRun = r
                    main.postDelayed(r, 20_000L)
                    return@execute
                }
                songs.clear()
                val item = item(song)
                main.post {
                    player.clearMediaItems()
                    player.setMediaItem(item)
                    player.prepare()
                    player.play()
                }
            } catch (e: Exception) {
                if (shelved != null || fromShelf(station.id, null)) {
                    Radio.status = "Can't reach 10FWD: playing a kept song"
                    Radio.changed()
                    val r = Runnable { endOfQueue() }
                    retryRun = r
                    main.postDelayed(r, 30_000L)
                } else fail(e)
            }
        }
    }

    /** Play a kept song of this channel from the phone. True when there was one. */
    private fun fromShelf(stationId: String?, notId: String?): Boolean {
        val song = Keep.pick(stationId, notId) ?: return false
        val item = item(song)
        main.post {
            dropAhead()
            player.addMediaItem(item)
            player.seekTo(player.mediaItemCount - 1, 0L)
            player.prepare()
            player.play()
            trimHistory()
        }
        return true
    }

    /**
     * A song you picked by hand. It starts now, and the radio stays on the channel it came from so
     * the station carries on behind it - picking one song does not end the radio.
     *
     * Anything the radio had already loaded ahead is thrown away first: that was its guess at what
     * you wanted next, and you have just said otherwise.
     */
    fun playNow(song: Song, stationId: String?, stationName: String?) {
        cancelRetry()   // you have said what you want to hear; nothing pending gets to override it
        clearLineup()
        if (!stationId.isNullOrEmpty()) {
            Radio.stationId = stationId
            Radio.stationName = stationName ?: stationId
            Prefs.lastStation = stationId
        }
        main.post {
            liveStop()      // a song picked by hand is this phone's own; the live channel is rejoined after it
            dropAhead()
            val item = item(song)
            player.addMediaItem(item)
            player.seekTo(player.mediaItemCount - 1, 0L)
            player.prepare()
            player.play()
        }
    }

    // ---------------------------------------------------------------- a list played through (Shuffle all)
    // The rest of the list waits here, on the phone. Songs lined up by hand on the server still come first, and
    // when the list runs out the radio carries on with the channel by itself.
    private val lineup = java.util.concurrent.ConcurrentLinkedDeque<Song>()
    private val fromLineup = ConcurrentHashMap<String, Song>()      // handed to the player from the list, maybe not heard yet

    @Volatile private var listOrder: Map<String, Int> = emptyMap()
    @Volatile private var lineTurn = 0      // goes up when the line is thrown away, so a song still being fetched knows

    private fun clearLineup() {
        lineTurn++
        lineup.clear()
        fromLineup.clear()
    }

    /** Songs of the list that were handed out but not heard go back to their own places in it. Main thread. */
    private fun putBack(ids: List<String>) {
        val back = ids.mapNotNull { fromLineup.remove(it) }
        if (back.isEmpty()) return
        val all = (back + lineup).sortedBy { listOrder[it.id] ?: Int.MAX_VALUE }
        lineup.clear()
        lineup.addAll(all)
    }

    /** Play these, in this order, starting now. */
    fun playList(list: List<Song>, stationId: String?, stationName: String?) {
        val first = list.firstOrNull() ?: return
        playNow(first, stationId, stationName)
        listOrder = list.withIndex().associate { (i, s) -> s.id to i }
        lineup.addAll(list.drop(1))
    }

    /** The next song of the list being played, or null when the radio should choose. Background thread. */
    private fun nextOfList(exclude: Collection<String>): Song? {
        if (lineup.isEmpty()) return null
        val up = Api.base != null || Api.resolve(true) != null
        if (up) try {
            if (Api.queueIds().isNotEmpty()) return null    // something was lined up by hand: the server hands that out first
        } catch (e: Exception) {
            // it cannot say; the list goes on
        }
        while (true) {
            val song = lineup.poll() ?: return null
            if (song.id in exclude) continue
            if (Api.base == null && localUri(song) == null) continue      // no computer and not on the phone
            fromLineup[song.id] = song
            return song
        }
    }

    /** The song's file on this phone, from the shelf or from a download. */
    private fun localUri(song: Song): String? =
        Keep.file(song)?.let { android.net.Uri.fromFile(it).toString() } ?: Downloads.uri(this, song.id)

    /**
     * Something new went into the line. Throw away the song the radio had loaded ahead and ask
     * again, so what was just lined up is genuinely the next thing heard rather than the one after.
     */
    fun requeue() {
        main.post {
            if (liveId != null) return@post     // a live channel keeps its own order
            lineTurn++
            putBack(((player.currentMediaItemIndex + 1).coerceAtLeast(0) until player.mediaItemCount).map { player.getMediaItemAt(it).mediaId })
            dropAhead()
            prefetch()
        }
    }

    private fun cancelRetry() {
        retryRun?.let { main.removeCallbacks(it) }
        retryRun = null
    }

    /** Where the song has got to, and how long it is, in milliseconds. (0, 0) when nothing is on. */
    fun position(): Pair<Long, Long> {
        val d = player.duration
        return player.currentPosition.coerceAtLeast(0L) to (if (d > 0) d else 0L)
    }

    /** Move within the song that is playing. */
    fun seekWithin(ms: Long) {
        main.post { if (liveId == null) player.seekTo(ms.coerceAtLeast(0L)) }
    }

    /** Drop everything loaded after the song playing now. Safe when nothing is loaded at all. */
    private fun dropAhead() {
        val from = (player.currentMediaItemIndex + 1).coerceAtLeast(0)
        if (player.mediaItemCount > from) player.removeMediaItems(from, player.mediaItemCount)
    }

    fun skip() {
        main.post {
            if (liveId != null) {
                liveSkip()
                return@post
            }
            // tell the server it was skipped, and how far in (an early skip is a vote against it)
            val song = Radio.song
            if (song != null && player.mediaItemCount > 0) {
                val at = player.currentPosition.coerceAtLeast(0L) / 1000.0
                val dur = player.duration.let { if (it > 0) it / 1000.0 else 0.0 }
                val station = Radio.stationId
                if (station != null && station != "all") {
                    io.execute {
                        try {
                            Api.skip(song.id, at, dur)
                        } catch (e: Exception) {
                            // a lost vote is not worth telling anybody about
                        }
                    }
                }
            }
            if (player.hasNextMediaItem()) {
                player.seekToNextMediaItem()
                player.play()
            } else {
                endOfQueue()
            }
        }
    }

    /**
     * Back a song, the way every music player does it: near the start of a song it goes to the one before,
     * later in a song it goes back to the beginning of this one. Songs already heard stay in the list, so
     * the lock screen's back button works too.
     */
    fun previous() {
        main.post {
            if (liveId != null) return@post     // a live channel has no going back
            if (player.currentPosition > 5_000L || !player.hasPreviousMediaItem()) {
                player.seekTo(0L)
                player.play()
            } else {
                player.seekToPreviousMediaItem()
                player.play()
            }
        }
    }

    fun playPause() {
        main.post {
            if (liveId != null) {
                if (livePaused) liveResume()
                else {
                    livePaused = true
                    player.pause()
                }
                return@post
            }
            if (player.isPlaying) player.pause()
            else if (player.mediaItemCount > 0) player.play()
        }
    }

    fun heart() {
        val song = Radio.song ?: return
        io.execute {
            try {
                val liked = Api.like(song.id)
                val updated = song.copy(liked = liked)
                songs[song.id] = updated
                Radio.song = updated
                Radio.liked = liked
                Radio.status = if (liked) "Kept: saved on the server" else "Not kept any more"
            } catch (e: Exception) {
                fail(e)
                return@execute
            }
            Radio.changed()
        }
    }

    /** Live was switched off for this channel from this phone: ask the computer now instead of at the next look. */
    fun leftLive(stationId: String) {
        main.post { if (liveId == stationId) liveKick() }
    }

    /** The heart was changed from a list: keep what is on the air in step. */
    fun hearted(songId: String, liked: Boolean) {
        songs[songId]?.let { songs[songId] = it.copy(liked = liked) }
        Radio.song?.takeIf { it.id == songId }?.let {
            Radio.song = it.copy(liked = liked)
            Radio.liked = liked
            Radio.changed()
        }
    }

    /** minutes: -1 stop after this song, 0 off, otherwise stop in that many minutes. */
    fun sleep(minutes: Int) {
        sleepRun?.let { main.removeCallbacks(it) }
        sleepRun = null
        Radio.sleepAt = 0L
        Radio.stopAfterSong = false
        when {
            minutes < 0 -> {
                Radio.stopAfterSong = true
                Radio.status = "Stopping after this song"
            }
            minutes > 0 -> {
                val ms = minutes * 60_000L
                val r = Runnable {
                    player.pause()
                    Radio.sleepAt = 0L
                    Radio.status = "Sleep timer: stopped"
                    Radio.changed()
                }
                sleepRun = r
                Radio.sleepAt = System.currentTimeMillis() + ms
                main.postDelayed(r, ms)
                Radio.status = "Stopping in $minutes minutes"
            }
            else -> Radio.status = "Sleep timer off"
        }
        Radio.changed()
    }

    // ---------------------------------------------------------------- a live channel
    // One station for everyone. The computer keeps the song that is on and the moment it started; this asks
    // every few seconds, plays that song at that place, and nudges the speed by a few percent to stay there.
    // No songs are lined up ahead, nothing is counted from here (the computer counts a live song once), and
    // Next is the owner's skip for everybody.

    private fun onMain(r: () -> Unit) {
        if (Looper.myLooper() == Looper.getMainLooper()) r() else main.post { r() }
    }

    /** The computer's clock, as near as this phone can tell (seconds). */
    private fun liveClockNow(): Double = android.os.SystemClock.elapsedRealtime() / 1000.0 + liveOff

    /**
     * Set the two clocks side by side from one answer. Of the last eight answers (about a minute) the quickest
     * is the one believed: a slow answer says little about when the computer wrote it.
     */
    private fun liveClock(n: Api.LiveNow) {
        if (n.serverTime <= 0.0) return
        liveSeen.addLast(n.rttMs to (n.serverTime - n.askedMs / 1000.0))
        while (liveSeen.size > 8) liveSeen.removeFirst()
        val best = liveSeen.minByOrNull { it.first } ?: return
        liveRtt = best.first
        liveOff = best.second
    }

    private var liveListRaw: String? = null
    private var liveList: Set<String> = emptySet()

    /** Does the channel list, as last seen, call this channel live? */
    private fun listedLive(id: String?): Boolean {
        if (id == null || id == liveDenied || !Prefs.followLive) return false
        val raw = Prefs.stationsJson
        if (raw != liveListRaw) {
            liveListRaw = raw
            liveList = Keep.stations().filter { it.live }.map { it.id }.toSet()
        }
        return id in liveList
    }

    private fun liveTune(id: String, name: String) {
        cancelRetry()
        clearLineup()
        Radio.stationId = id
        Radio.stationName = name
        Radio.status = "Tuning to $name…"
        Prefs.lastStation = id
        Radio.changed()
        onMain {
            liveStop()
            liveId = id
            liveSound = android.os.SystemClock.elapsedRealtime()
            Radio.live = true
            Radio.changed()
            liveAsk()
            main.postDelayed(liveTick, 1000L)
        }
    }

    /** Back to an ordinary radio: nothing of the live channel is left running. Main thread. */
    private fun liveStop() {
        main.removeCallbacks(liveTick)
        liveStartRun?.let { main.removeCallbacks(it) }
        liveStartRun = null
        if (liveSpeed != 1f) {
            liveSpeed = 1f
            player.setPlaybackSpeed(1f)
        }
        liveId = null
        liveSongId = null
        liveHold = false
        livePaused = false
        liveAsking = false
        liveAgain = false
        liveFailing = false
        liveLead = 0L
        liveMeasure = false
        liveRtt = Long.MAX_VALUE
        liveSeen.clear()
        warmWriter?.cancel()
        warmId = null
        liveWake?.let { if (it.isHeld) it.release() }
        if (Radio.live) {
            Radio.live = false
            Radio.liveListeners = 0
            Radio.changed()
        }
    }

    /**
     * The player lets go of its own lock the moment it is not playing, and a live channel has exactly such
     * moments: the second of quiet before a song, and an ask at the end of one. Held half a minute at a time,
     * and not at all once a channel has had nothing on for ten minutes.
     */
    private fun liveAwake() {
        val w = liveWake ?: (getSystemService(POWER_SERVICE) as android.os.PowerManager)
            .newWakeLock(android.os.PowerManager.PARTIAL_WAKE_LOCK, "tenforward:live")
            .also {
                it.setReferenceCounted(false)
                liveWake = it
            }
        w.acquire(30_000L)
    }

    private var liveAgain = false       // asked for while an ask was out: ask once more when it is back
    private var liveFailing = false     // the last ask did not get through

    /** Ask now, whatever the clock says. */
    private fun liveKick() {
        liveAsked = 0L
        main.removeCallbacks(liveTick)
        main.post(liveTick)
    }

    /** Once a second while a live channel is on: ask when it is time, and keep in step. */
    private val liveTick = object : Runnable {
        override fun run() {
            main.removeCallbacks(this)
            if (liveId == null) return
            main.postDelayed(this, 1000L)
            if (livePaused) return
            val now = android.os.SystemClock.elapsedRealtime()
            if (player.isPlaying || liveHold) liveSound = now
            if (now - liveSound < 600_000L) liveAwake()
            val over = liveSongId != null && liveClockNow() - liveStarted >= liveDur + 0.1
            val every = if (liveFailing) 20_000L else 8_000L
            if ((over && now - liveAsked >= 900L) || now - liveAsked >= every) liveAsk()
            liveAlign()
        }
    }

    private fun liveAsk() {
        val id = liveId ?: return
        if (liveAsking) {
            liveAgain = true
            return
        }
        liveAsking = true
        liveAgain = false
        liveAsked = android.os.SystemClock.elapsedRealtime()
        io.execute {
            var got: Api.LiveNow? = null
            var err: Exception? = null
            try {
                ensureBase()
                got = Api.now(id)
            } catch (e: Exception) {
                err = e
            }
            main.post {
                liveAsking = false
                if (liveId != id) return@post
                val e = err
                val n = got
                if (e != null) liveLost(id, e) else if (n == null) liveOver(id) else liveApply(id, n)
                if (liveAgain && liveId == id) {
                    liveAgain = false
                    liveAsk()
                }
            }
        }
    }

    private fun liveApply(id: String, n: Api.LiveNow) {
        liveFailing = false
        liveClock(n)
        // the first answer on a new connection is slow, and a slow answer is a poor clock: ask once more straight away
        if (liveRtt > 150L && liveSeen.size <= 2) main.postDelayed({ if (liveId == id) liveAsk() }, 300L)
        val was = Radio.status
        val heard = Radio.liveListeners
        Radio.liveListeners = n.listeners
        val song = n.song
        if (song == null) {
            askForOne(id)
            if (!player.isPlaying) Radio.status = "Nothing ready on ${Radio.stationName} yet - making one"
            if (Radio.status != was || heard != n.listeners) Radio.changed()
            return
        }
        if (was.startsWith("Can't reach") || was.startsWith("Cannot reach") || was.startsWith("Nothing ready") || was.startsWith("Tuning")) Radio.status = ""
        liveDur = n.duration
        if (song.id != liveSongId || Math.abs(n.started - liveStarted) > 0.05) liveLoad(song, n.started)
        n.next?.let { liveWarm(it) }
        if (Radio.status != was || heard != n.listeners) Radio.changed()
    }

    /** The computer says this channel is not live (any more): carry on as an ordinary radio. */
    private fun liveOver(id: String) {
        val had = liveSongId != null && player.isPlaying
        liveDenied = id
        liveStop()
        if (Radio.status.startsWith("Tuning")) Radio.status = ""
        Radio.changed()
        if (had) prefetch() else endOfQueue()
    }

    /**
     * This phone's own switch, the LIVE mark by the title. Off: leave the live channel and play it as an ordinary
     * radio from the song that is on, at the place it is at (now its own: pause carries on, it can be wound, Next
     * and Previous are this phone's). On: join the channel that is tuned where it is right now. Remembered on
     * this phone, for every channel, until it is tapped again.
     */
    fun followLive(on: Boolean) {
        main.post {
            Prefs.followLive = on
            val id = Radio.stationId
            if (!on) {
                if (liveId != null) liveLeave()
            } else if (liveId == null && id != null && id != "all") {
                liveDenied = null
                if (listedLive(id)) liveTune(id, Radio.stationName)
            }
            Radio.changed()
        }
    }

    /** Out of the live channel by this phone's own choice; the song that is on stays on. Main thread. */
    private fun liveLeave() {
        val held = liveHold                         // loaded and waiting out the second of quiet: start it now
        val had = liveSongId != null && player.mediaItemCount > 0 && (player.isPlaying || livePaused || held || player.playWhenReady)
        liveStop()
        if (Radio.status.startsWith("Tuning") || Radio.status.startsWith("Live:")) Radio.status = ""
        Radio.changed()
        if (!had) {
            endOfQueue()                            // nothing was on yet: tune it the ordinary way
            return
        }
        if (held) player.play()
        prefetch()                                  // line up this phone's own next songs
    }

    private fun liveLost(id: String, e: Exception) {
        val first = !liveFailing
        liveFailing = true
        if (e is Api.AuthNeeded) {
            if (first) fail(e)
            return
        }
        if (player.isPlaying || livePaused || liveHold) return     // what is on keeps playing; the next ask tries again
        liveSongId = null
        if (fromShelf(id, null)) {
            Radio.status = "Can't reach 10FWD: playing a kept song"
            Radio.changed()
        } else if (first) fail(e)
    }

    /** Put the channel's song on, at the place the clock says (or waiting for its moment). */
    private fun liveLoad(song: Song, started: Double) {
        liveStartRun?.let { main.removeCallbacks(it) }
        liveStartRun = null
        if (Radio.stopAfterSong && liveSongId != null) {
            Radio.stopAfterSong = false
            livePaused = true
            player.pause()
            Radio.status = "Sleep timer: stopped"
            Radio.changed()
            return
        }
        songs.clear()
        val item = item(song)
        liveSongId = song.id
        liveStarted = started
        android.util.Log.d("TenFwdLive", "load ${song.id} \"${song.title}\" at %.2f".format(liveClockNow() - started))
        liveRate(1f)
        val want = liveClockNow() - started
        if (want < 0.0) {
            player.setMediaItem(item, 0L)
            player.prepare()
            liveArm(-want)
        } else {
            liveHold = false
            liveMeasure = false     // a first load is slower than a jump within a song: it teaches nothing about jumps
            liveFresh = true
            player.setMediaItem(item, (want * 1000).toLong() + liveLead)
            player.prepare()
            if (!livePaused) player.play()
        }
    }

    /** Loaded and silent until its moment: the second of quiet between two songs. */
    private fun liveArm(seconds: Double) {
        liveHold = true
        liveMeasure = false
        liveFresh = false
        player.pause()
        liveAwake()
        val r = Runnable {
            liveStartRun = null
            liveHold = false
            if (liveId != null && !livePaused) player.play()
        }
        liveStartRun = r
        main.postDelayed(r, (seconds * 1000).toLong().coerceIn(0L, 5_000L))
    }

    /** More than 1.2 s out: jump. Less: a few percent faster or slower until it is right. */
    private fun liveAlign() {
        if (liveHold || livePaused) return
        val sid = liveSongId ?: return
        if (player.playbackState != Player.STATE_READY || !player.isPlaying) return
        if (player.currentMediaItem?.mediaId != sid) return
        val want = liveClockNow() - liveStarted
        if (want < 0.0 || want > liveDur + 0.5) return
        val d = want - player.currentPosition / 1000.0
        if (liveMeasure) {
            // how the last jump landed: aim the next one further on by half of that (loading takes a moment)
            liveMeasure = false
            liveLead = (liveLead + (d * 500).toLong()).coerceIn(0L, 5_000L)
        }
        // one line every ten seconds, or when it is out: `adb logcat -s TenFwdLive` shows how well it holds
        if (Math.abs(d) > 0.05 || ++liveLogged % 10 == 0)
            android.util.Log.d("TenFwdLive", "song=$sid want=%.2f out=%+.3f rate=%.3f lead=%d rtt=%d".format(want, d, liveSpeed, liveLead, liveRtt))
        // Joining mid-song, loading leaves it most of a second behind: one jump there, in the first moments,
        // is better than ten seconds of catching up. After that only a real gap is jumped.
        val jump = if (liveFresh) 0.3 else 1.2
        liveFresh = false
        if (Math.abs(d) > jump) {
            liveRate(1f)
            liveMeasure = true
            player.seekTo((want * 1000).toLong() + liveLead)
        } else if (Math.abs(d) > 0.05) {
            liveRate((1.0 + (d * 0.3).coerceIn(-0.06, 0.06)).toFloat())
        } else liveRate(1f)
    }

    private fun liveRate(r: Float) {
        if (Math.abs(r - liveSpeed) < 0.004f) return
        liveSpeed = r
        player.setPlaybackSpeed(r)
    }

    /** Play pressed after a pause: rejoin the channel where it is now, not where this phone left it. */
    private fun liveResume() {
        livePaused = false
        if (player.playbackState == Player.STATE_IDLE) liveSongId = null     // stopped after errors: load afresh
        val sid = liveSongId
        if (sid == null) {
            if (player.mediaItemCount > 0 && player.playbackState != Player.STATE_IDLE) player.play()   // a kept song
        } else if (!liveHold && player.currentMediaItem?.mediaId == sid) {
            val want = liveClockNow() - liveStarted
            if (want < 0.0) liveArm(-want)
            else if (want < liveDur - 0.3) {
                liveMeasure = true
                player.seekTo((want * 1000).toLong() + liveLead)
                player.play()
            }
        }
        liveKick()
    }

    /** Next on a live channel: the owner moves it on for everybody; anyone else is told why not. */
    private fun liveSkip() {
        val id = liveId ?: return
        io.execute {
            try {
                ensureBase()
                if (!Api.liveSkip(id)) {
                    Radio.status = "Live: only the owner can skip (it skips for everyone)"
                    Radio.changed()
                    return@execute
                }
            } catch (e: Exception) {
                main.post { fail(e) }
                return@execute
            }
            main.post { if (liveId == id) liveKick() }
        }
    }

    /** Pull the song after this one onto the phone while this one plays, so it starts on its moment. */
    private fun liveWarm(song: Song) {
        if (warmId == song.id || Keep.file(song) != null) return
        val url = Api.mediaUrl(song)
        if (!url.startsWith("http")) return
        warmId = song.id
        warmWriter?.cancel()
        warm.execute {
            try {
                val w = CacheWriter(cached.createDataSource(), DataSpec(android.net.Uri.parse(url)), null, null)
                warmWriter = w
                w.cache()
            } catch (e: Exception) {
                // it still plays, only with a moment's wait at its start
            }
        }
    }

    // ---------------------------------------------------------------- inside
    private fun item(song: Song): MediaItem {
        songs[song.id] = song
        // a song on the shelf plays from the phone: no network, no data, and it works with the computer off
        return MediaItem.Builder()
            .setUri(localUri(song) ?: Api.mediaUrl(song))
            .setMediaId(song.id)
            .setMediaMetadata(
                MediaMetadata.Builder()
                    .setTitle(song.title)
                    // a cover belongs on the lock screen too - that is the only place the song is
                    // named when the phone is in a pocket or a dash mount
                    .setArtist("10FWD · " + Radio.stationName)
                    .setAlbumTitle(song.coverLine() ?: song.style.take(70))
                    .build()
            )
            .build()
    }

    /**
     * The song on now is being left (Next, Back, it ended, or it would not play). If it was not counted
     * as heard yet, count it now. A song skipped inside its first 10 seconds used to stay "never played",
     * and the server serves never-played songs oldest first, so it came straight back after the next one.
     */
    private fun leaving(next: MediaItem?) {
        val id = nowId ?: return
        if (next?.mediaId == id) return    // the same song reloaded after a dropout, not a new one
        nowId = null
        if (nowCounted) return
        val station = Radio.stationId
        io.execute {
            try {
                Api.played(id, station)
            } catch (e: Exception) {
                // the phone still leaves it out of its next asks; see lineIds()
            }
        }
    }

    /** The songs this phone has on, the one playing first: then the ones loaded ahead and the last few heard. */
    private fun lineIds(): List<String> {
        val out = ArrayList<String>()
        Radio.song?.id?.let { out.add(it) }
        val at = player.currentMediaItemIndex
        val n = player.mediaItemCount
        if (at in 0 until n) {
            for (i in at until n) out.add(player.getMediaItemAt(i).mediaId)
            for (i in (at - 1) downTo (at - 3).coerceAtLeast(0)) out.add(player.getMediaItemAt(i).mediaId)
        }
        return out.filter { it.isNotEmpty() }.distinct()
    }

    private fun onItemStart(mediaItem: MediaItem?) {
        markPlayed?.let { main.removeCallbacks(it) }
        val song = mediaItem?.mediaId?.let { songs[it] }
        Radio.song = song
        Radio.liked = song?.liked ?: false
        if (song != null) Radio.status = ""
        Radio.changed()
        nowId = song?.id
        nowCounted = false
        if (liveId != null) {
            nowCounted = true   // the computer counts a live song itself, once however many are listening
            return
        }
        if (song != null) {
            val r = Runnable {
                nowCounted = true
                io.execute {
                    try {
                        Api.played(song.id, Radio.stationId)
                    } catch (e: Exception) {
                        // a missed play count is not worth telling anybody about
                    }
                }
            }
            markPlayed = r
            main.postDelayed(r, 10_000L)
        }
        prefetch()
    }

    /** Keep one song loaded behind the current one so the notification's next button always works. */
    private fun prefetch() {
        val stationId = Radio.stationId ?: return
        main.post {
            if (liveId != null) return@post     // the computer says what is next; see liveWarm
            if (lineup.isEmpty() && listedLive(stationId)) return@post  // a live channel with this phone's own song on (picked by hand, or it went live since): join at the end of it
            if (fetching) return@post
            // two ahead rather than one: each is already being pulled into the cache, so this is
            // how far out of signal the radio can go and still have something to play
            if (player.mediaItemCount - (player.currentMediaItemIndex + 1) >= 2) return@post
            fetching = true
            val turn = lineTurn
            val exclude = lineIds()
            io.execute {
                try {
                    val song = nextOfList(exclude) ?: run {
                        ensureBase()
                        Api.next(stationId, exclude)
                    }
                    if (song != null) {
                        val item = item(song)
                        main.post {
                            if (turn != lineTurn && fromLineup.containsKey(song.id)) {
                                // the line was thrown away while this one was on its way: back to its place, and ask again
                                putBack(listOf(song.id))
                                prefetch()
                                return@post
                            }
                            // Next may have been pressed while the server was asked; never line up a
                            // song that is already on or already waiting
                            if (song.id !in lineIds()) {
                                player.addMediaItem(item)
                                trimHistory()
                            }
                        }
                    }
                } catch (e: Exception) {
                    // the next song can wait; the end of this one asks again
                } finally {
                    fetching = false
                }
            }
        }
    }

    private fun endOfQueue() {
        cancelRetry()
        if (Radio.stopAfterSong) {
            Radio.stopAfterSong = false
            if (liveId != null) livePaused = true
            Radio.status = "Sleep timer: stopped"
            Radio.changed()
            return
        }
        val stationId = Radio.stationId ?: return
        if (liveId != null) {
            // the song ran out before the computer was heard from: ask now
            liveKick()
            return
        }
        if (lineup.isEmpty() && listedLive(stationId)) {
            // back on a live channel after a song picked by hand: rejoin it where it is now
            liveTune(stationId, Radio.stationName)
            return
        }
        val exclude = Radio.song?.id
        val line = lineIds()
        io.execute {
            try {
                val song = nextOfList(line) ?: run {
                    ensureBase()
                    Api.next(stationId, line)
                }
                if (song == null) {
                    askForOne(stationId)
                    Radio.status = "Waiting for the next song to finish being made…"
                    Radio.changed()
                    val r = Runnable { endOfQueue() }
                    retryRun = r
                    main.postDelayed(r, 20_000L)
                    return@execute
                }
                val item = item(song)
                main.post {
                    // the songs already heard stay in the list so Back works; only the very old ones go
                    player.addMediaItem(item)
                    player.seekTo(player.mediaItemCount - 1, 0L)
                    player.prepare()
                    player.play()
                    trimHistory()
                }
            } catch (e: Exception) {
                // Offline this is where the music used to simply end: fail() set a status string and
                // scheduled nothing, so the radio stayed dead until somebody picked the phone up.
                // A kept song of this channel plays from the phone meanwhile, and it keeps asking.
                // The player is read on the main thread only. Reading it here, on the background
                // thread, threw (ExoPlayer refuses other threads) and crashed the app every time
                // Ten Forward could not be reached at the end of a song or on Next.
                main.post {
                    if (!player.isPlaying && fromShelf(stationId, exclude)) {
                        Radio.status = "Can't reach 10FWD: playing a kept song"
                        Radio.changed()
                    } else fail(e)
                }
                val r = Runnable { endOfQueue() }
                retryRun = r
                main.postDelayed(r, 20_000L)
            }
        }
    }

    /** Keep at most this many songs behind the one playing, so a long night does not grow without end. */
    private fun trimHistory() {
        val keepBehind = 12
        val drop = player.currentMediaItemIndex - keepBehind
        if (drop > 0) player.removeMediaItems(0, drop)
    }

    private fun onError(error: PlaybackException) {
        // Where the song had got to. Losing signal at 2:40 used to start the song again at 0:00
        // because nobody wrote this down.
        val wasAt = player.currentPosition.coerceAtLeast(0L)
        if (!retried) {
            retried = true
            val song = Radio.song
            io.execute {
                Api.resolve(true)   // the address may have moved (wifi to mobile data, or back)
                if (song != null) {
                    val item = item(song)
                    main.post {
                        val at = player.currentMediaItemIndex
                        if (at in 0 until player.mediaItemCount) player.replaceMediaItem(at, item)
                        else player.setMediaItem(item)
                        player.prepare()
                        if (wasAt > 3_000L) player.seekTo(wasAt)    // carry on, do not start again
                        player.play()
                    }
                }
            }
            return
        }
        failsInARow++
        if (failsInARow >= 4) {
            failsInARow = 0
            if (liveId != null) livePaused = true
            player.stop()
            Radio.status = "Songs on this channel would not play, stopped"
            Radio.changed()
            ErrorLog.note("player", "stopped after 4 songs in a row would not play: ${error.errorCodeName}", error)
            io.execute { Api.log("android-play-error-stop", Radio.song?.id) }
            return
        }
        Radio.status = "That song would not play, moving on"
        Radio.changed()
        ErrorLog.note("player", "\"${Radio.song?.title ?: "a song"}\" would not play: ${error.errorCodeName}", error)
        io.execute { Api.log("android-play-error", Radio.song?.id) }
        if (liveId != null) liveSongId = null    // load whatever the channel has on at the next ask
        endOfQueue()
    }

    /**
     * Ask the server to make one for this channel. Best effort and rate limited to once a minute
     * per channel: the point is to nudge a dry channel, not to pile up a queue from a retry loop.
     */
    private var lastAsk = HashMap<String, Long>()

    private fun askForOne(stationId: String?) {
        val id = stationId ?: return
        if (id == "all" || id == "favorites") return
        val t = android.os.SystemClock.elapsedRealtime()
        if (t - (lastAsk[id] ?: 0L) < 60_000L) return
        lastAsk[id] = t
        io.execute {
            try {
                Api.generate(id)
            } catch (e: Exception) {
                // nothing to do about it out here; the retry will come back round
            }
        }
    }

    private fun ensureBase() {
        if (Api.base == null && Api.resolve(true) == null) throw Api.Unreachable()
    }

    private fun fail(e: Exception) {
        Radio.status = when (e) {
            is Api.AuthNeeded -> "Sign in: More, then Settings"
            is Api.Unreachable -> "Cannot reach 10FWD. Check the addresses in Settings"
            else -> e.message ?: "Something went wrong"
        }
        if (e !is Api.AuthNeeded) ErrorLog.note("radio", Radio.status, e)
        Radio.changed()
    }
}
