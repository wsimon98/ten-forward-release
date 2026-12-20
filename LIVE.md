# Live channels

A channel with **Live** ticked is one station for everyone: whoever tunes in hears the same song at the same
moment, and lands in the middle of it if it has already begun. An ordinary channel (the box unticked) is what it
always was: each listener gets their own next song.

The switch is in the channel editor, next to Replay (Favorites has its own tick at the top of its editor).

## What changes on a live channel

| | Ordinary channel | Live channel |
|---|---|---|
| Who picks the next song | each listener asks for their own | the server, once, for everybody |
| Tuning in | a song from its start | the song that is on, at the place it has reached |
| Skip / Next | yours alone | the owner's Skip (and Never again) moves the channel on for everyone; other listeners have no skip |
| Winding on or back | yes | no |
| Pause, then play | carries on where you stopped | joins where the channel is now |
| A play is counted | once per listener | once per song |
| Songs you lined up yourself | play first | wait until you leave the live channel |
| Hearts | as always | as always |

Between two songs there is one second of quiet, so every listener has the next one loaded and starts it together.

## Your own way out: the LIVE button

Any listener can step out of live for themselves, and back in. It is a switch for that browser or that phone, not
the channel's Live box: nothing changes for the channel or for anyone else, and the channel is not skipped.

| Where | The button |
|---|---|
| The app's web page | in the player bar, left of play: red "● LIVE", or grey "LIVE OFF" |
| The public dial (`/listen/`) | beside NEXT |
| The phone app (1.11.0) | at the right of the song title |

It shows only while the tuned channel is a live one.

- Off: the song that is on keeps playing from where it is, now your own. Pause carries on from the same place,
  the seek bar works, Next is your own next song (the ordinary radio: `/api/radio/next`, the play counted from the
  listener after 10 seconds, a skip is the ordinary vote). On the phone Previous goes back too. Switched off while
  paused, the song stays paused there.
- On: you join the tuned channel where it is right now.
- Remembered where it was pressed, for every channel, until it is pressed again: in the browser (`tf:liveOff` for
  the app's page, `tf-listen:liveOff` for the public dial, both in the browser's own storage) and on the phone
  (`Prefs.followLive`, which the car uses too: Android Auto has the same player and no switch of its own).
- Pause, the seek bar and Previous do not flip the switch by themselves: a stray drag should not take a listener
  off the air for good.
- The server keeps no record of it. It already serves a live channel to an ordinary listener (an older phone app
  uses that door), so the switch is all in the players: `liveToggle` and `listedLive` in `static/app.js`, the
  `btn-live` handler in `static/listen/app.js`, `PlaybackService.followLive` / `liveLeave` in the phone app.

The public dial has the button as well, on purpose: a listener there is never the owner, so on a live channel
they had no Next and no real pause at all. The button gives both back without touching what everyone else hears.

## Where things are

| Piece | File |
|---|---|
| The schedule (what is on, when it started, what comes next) | `live.py` |
| The stream for radio apps (a general clock-paced sender) | `airwave.py` |
| The owner's doors: `/api/radio/now`, `/api/radio/<id>/live/skip`, `/api/radio/<id>/live.mp3` | `server.py` |
| The public dial's doors: `/listen/api/now`, `/listen/live/<id>.mp3` | `listen.py` |
| The switch | `stations.live` (`db.py`), the Live box in `static/index.html` |
| The players | `static/app.js` (look for "live channels"), `static/listen/app.js`, the phone's `PlaybackService.kt` |
| Checks | `test_live.py` (development tree only; only ever run in a copy of the app) |

`docs/API.md` has the contract for a client ("Live channels").

## How the schedule moves

- The server keeps, per live channel, the song on now, the moment it started and the song after it. It is also
  written to the settings table (`live_now:<channel>`), so a restart carries on in the same song.
- It moves only when somebody asks: a listener's page (every 8 seconds, and when its song runs out) or the stream.
  There is no thread of its own.
- The song after the current one is picked when the current one starts, by the same picker the radio always used
  (fresh songs first, hearted ones about one in three, never the last five). It is checked again at the change:
  a song deleted or banned in the meantime is replaced, and so is one whose heart came off while it waited its
  turn on Favorites.
- A song banned or deleted while it is on is cut, and the channel moves on for everyone.
- With nobody listening for 45 seconds the channel stops moving on. A song still running when the next listener
  arrives is joined where it is; otherwise they get a song from its start. Nothing is played to an empty room and
  nothing is counted for it.
- Anyone on a live channel (a page or a radio app) counts as tuned in, so the radio keeps the channel stocked,
  as it does for an ordinary channel somebody is on.

## How a page stays in step

The page works out the server's clock from each answer (so a PC with the wrong time is fine), plays the song at
`server clock - started`, and looks once a second. More than 1.2 seconds out (a late join, a stall, a tab that
slept): it jumps to the right place. A little out: it plays up to 6 % faster or slower until it is right, which
cannot be heard, where a jump can. The clock is taken from the quickest answer, so a slow or uneven line (a
proxy, a phone network) costs a few hundredths of a second, not the delay of the line.

## A radio app

Every live channel is also one endless MP3 (192k) that VLC, a kitchen radio or a car can play (needs `ffmpeg`):

- `http://<this computer>:8410/listen/live/<channel id>.mp3`: open to anyone who can reach the app, for the
  channels the public dial may play (not Favorites, not My Songs).
- `http://<this computer>:8410/api/radio/<channel id>/live.mp3`: any channel, under the app's own sign-in rules
  (open when nobody has to sign in).

The channel editor shows the address once Live is saved. A radio app plays the same song as everyone else but a
few seconds behind, because it keeps a few seconds in hand before it starts; that is true of any radio stream.
The stream is encoded once per channel while anyone listens to it, whatever the number of listeners, and stops
ten seconds after the last one leaves. At most 40 radio apps on one channel.

## A new channel starts Live

- `POST /api/stations` for a channel that does not exist yet sets `live` to 1 unless the request says otherwise
  (so an older phone app, which never sends `live`, makes Live channels too). The web editor and the phone editor
  (app 1.10.1) open a new channel with Live ticked, and a new mash channel is Live (`radio.mash_station`). Saving
  an existing channel never changes its Live mark unless the request carries one.
- The channels a fresh install starts with are seeded Live too (`radio.seed_stations`; a starter file may say
  `"live": 0` for one). Favorites is the exception both ways: it is a view of hearted songs, so it is ordinary
  until someone ticks it.
- Not changed: the `live` column's own default (0) and every channel that already exists, so an install that
  upgrades keeps its channels as they were.
- What it means day to day: on a live channel nobody winds or goes back, a listener who is not the owner has no
  Next, the owner's Next and Never again move the channel on for everyone, and a phone app older than 1.10.0 still
  plays but out of step. The LIVE button is each listener's way out; unticking Live makes the channel ordinary
  for everybody.

## Favorites, My Songs and mash channels

- **Favorites** can be Live. It is a view of hearted songs, not a station with songs of its own, so the picker
  asks "is it hearted" where it would ask "is it on this channel"; a song unhearted while it waits its turn is
  not played. The public dial never shows or serves Favorites, live or not, and its radio address is the signed-in
  one only. Its tick is at the top of its editor on the web page and with the other switches in the phone app
  (1.11.1).
- **My Songs** is Live like any channel; the public dial does not serve it either.
- **A mash channel** picks through its sides exactly as it does when it is ordinary. Tried: ten songs in a row,
  none twice, from both sides.

## One sender for Screens and Live

`airwave.py` is the sender Screens had inside `screens.py`, made general: the caller says which file is due at a
moment and where in it. Screens answers from its clock (`_radio_due`), a live channel from its schedule
(`live._due`). Neither reads the other: a screen plays its own list by its own clock, so making a screen's channel
Live changes nothing on the screen, and a screen and a listener on the same channel do not hear the same song
(they never did). `tools/screen_radio.py` keeps its own copy of the sender on purpose: it has to run on a web
server without 10FWD.

## The phone app

App 1.10.0 (build 27) plays a live channel in step. `PlaybackService.kt`, "a live channel":

- A channel the list calls live (`Station.live`) is tuned with `liveTune`: the app asks `/api/radio/now` (`Api.now`),
  loads that one song at the place the clock says and plays it. No songs are lined up ahead, nothing is counted
  from the phone (`/played` and the skip vote are not sent), and the song after it is pulled into the phone's
  cache while this one plays (`liveWarm`), so it can start on its moment.
- The clock: each answer carries `server_time`; the phone sets it against its own clock at the middle of the call
  and believes the quickest of the last eight answers. The first answer on a new connection is slow, so it asks
  once more straight away.
- Once a second (`liveTick`): ask again every 8 seconds and when the song has run out; more than 1.2 s out, jump;
  less, play up to 6 % faster or slower until it is right. Joining mid-song, one early jump is allowed at 0.3 s.
- A change of song: the next one is loaded, held silent, and started on its moment (the second of quiet). A wake
  lock is held through that second and through the ask before it, because the player lets go of its own the
  moment it is not playing. It is not held once a channel has had nothing on for ten minutes.
- Pause is this phone's own; play rejoins the channel where it is now. No winding (the seek bar is off) and no
  going back: Previous says where the LIVE button is. Next in the app is the owner's skip for everybody
  (`/api/radio/{id}/live/skip`); anyone else is told only the owner can. On the lock screen and headphones a live
  channel has no Next: the player has no next song loaded, so Android does not offer one. That is left so on
  purpose, a headphone double-press should not move a station on for everyone.
- A song picked by hand (SONGS, the line) plays as this phone's own, and the live channel is rejoined after it.
- The computer says the channel is not live any more: the phone carries on as an ordinary radio from that song.
- The computer cannot be reached: what is on keeps playing; with nothing on, a kept song of the channel plays
  (out of step by nature) and it keeps asking.
- Android Auto: a live channel tapped in the car is joined where it is. Written, not driven in a car.
- The channel editor has the Live switch; LIVE shows on the dial, in the channel list and on the player line,
  with the number listening when there is more than one.
- `adb logcat -s TenFwdLive` prints how far out it is, every ten seconds and whenever it is more than 0.05 s.

## Checks that were run

All on a copy of the app with a copy of the database, on another port with song-making off. Nothing was tried
on a real database.

- `test_live.py --copy`: 51 of 51. An ordinary channel untouched; going live; ten listeners, one play; thirty
  changes of song on a made-up clock (one play each, each starting one second after the last ended, no early
  repeats); nobody listening (two empty hours counted one play, not forty); a restart carrying on in the same
  song; the song on now banned or deleted (the channel moves on); the next song banned, deleted or its file gone
  (never put on); the owner's skip; the owner's play queue left alone; what the stream is told; a one-song
  channel; an empty channel; the computer's clock set back.
- Two pages on one live channel in a browser, the app and the public dial, the second joining 35 seconds into the
  song: the same song, 55 to 60 thousandths of a second apart, steady over two minutes. After the owner's Skip
  both moved to the same next song. After a song ended by itself both started the next one together (under one
  thousandth apart). Pause for five seconds, then play: back at the channel's place (0.04 s out).
- An ordinary channel in the same browser: played from the start, counted after 10 seconds, Next gave another
  song, the seek bar worked.
- The LIVE button on the app's page and on the public dial: off while playing (same song, no jump, the seek bar
  back), pause then play carried on from the same place, a drag on the seek bar moved the song, Next gave
  another song while the channel stayed where it was, on again (0.02 to 0.03 s out), and the choice kept in the
  browser.
- The channel editor: the Live box saves, the LIVE mark shows on the channel, the radio-app address is shown, a
  new channel opens with Live ticked, and Favorites' own tick saves both ways.
- A fresh install (an empty database, the release's starter file): every starter channel Live, Favorites
  not; started again with one unticked, it stayed unticked.
- The stream: recorded for a minute across a change of song. No decoding errors, 192k, the second of quiet where
  the schedule put it (the next song began within about 0.02 s of its scheduled moment). Played in VLC for 22
  seconds from another computer, with sound.
- A listener who is not an admin (a second person, so everybody has to say who they are): hears the same song as
  the owner and is counted, their skip is refused (403) and the channel does not move, they cannot untick Live,
  their own-play door (the LIVE button) gives them a song and counts the play without moving the channel, the
  owner's skip moves them on with everyone, and they can open the radio address.
- Favorites made Live: a hearted song, eight in a row all hearted and none twice, a song unhearted while it
  waited its turn not played, the radio address answering, the public dial refusing it three ways.
- A mash channel made Live: ten songs in a row, none twice, from both of its sides.
- A slow line: every answer and the stream held back 0.15 s each way, give or take 0.05 s (a stand-in for a
  proxy or a phone network; the same machine, so the true clock difference is nil). The clock the listener works
  out was right to between 0.03 and 0.07 s, the song and its start the same, and the stream came through at the
  pace of the clock.
- A two-hour run: twelve listeners on four live channels (two ordinary ones, a mash and Favorites; a third of
  them through the slow line), two radio addresses open throughout (one through the slow line), the owner's
  skip sixteen times, one channel left with nobody on it for two and a half minutes. 17,600 answers, half of
  them inside 6 ms; 150 songs went on the air, none twice running, no two listeners told different things,
  exactly one second of quiet at each of the 130 changes that came by themselves, and one play counted for each
  song that went on. Both streams ran the full 7,200 seconds at 192k with no drop and no decoding error. The
  server's memory went from 721 to 743 MB with the same threads and open files, and its log has no error.
- The phone app on a lab phone (Android 14 emulator): joined mid-song (one jump, then 0.05 s out within five
  seconds and 0.01 to 0.04 s from then on); a song ending by itself with the screen off (the next one 0.13 s
  late at the first look, 0.01 s after seven seconds); the owner's Next; pause then play; one play per song with
  a second listener on the channel; an ordinary channel unchanged; the computer restarted under the playing
  phone; Live switched off under the playing phone; the editor's Live switch; the LIVE button every way (off
  while playing and while paused, Previous, seek, own Next, on again, still off after the app was closed);
  Favorites' Live switch in its editor, off and on (1.11.1), and Favorites playing live in step.

Not run, because they need a real phone, a car or the open internet:

- A real phone: Bluetooth (a speaker adds its own delay, which nothing here measures), mobile data, Android
  Auto in a car, kept songs with the computer out of reach.
- Listeners over the real internet through a real reverse proxy. A proxy that holds answers back (buffering) will
  delay the radio address by what it holds; the pages and the phone app do not depend on it.
- A live channel left on for a whole day.

Known small thing: a skip pressed in the second of quiet before a song starts takes effect the moment that song
would have started, not at once.
