# Blue Archive Timeline

Turn a Blue Archive replay into an editable EX skill timeline. The app reads the battle timer, cost before each cast, and skill cards from the video. Cursor tracking is optional. Analysis runs on your computer.

## Quick start (Windows)

1. Download and extract the Windows setup ZIP from [Releases](https://github.com/tnlong2203/BlueArchive-Timeline-Tool/releases). Keep the `app` folder next to the launcher.
2. Double-click **Start Blue Archive Timeline.bat**. The first run needs internet to install any missing tools. Next time, use the desktop shortcut.
3. In **Video**, choose a recording or paste a supported public video link. Set **Start** and **End**, or choose **Use whole video**, then click **Analyze video**.
4. Name any unfamiliar cards when prompted. Confirmed charge and stance card labels are remembered on this computer. In **Timeline**, use **Next to review** to check flagged rows, then **Export** to save CSV or plain text.

The Video tab shows scan progress and elapsed analysis time. In Timeline, select a cast and click **Play preview** to start up to five seconds before it and play through the rest of the analyzed range. Click or drag the seek bar to jump to a different video time. The table highlights the current row. While playing, select a row to jump to its cast time. Playback needs a local copy; the saved cast frame is still available without it.

## Updates

The version button is at the top right. The Windows app checks for published releases on launch and every five minutes while it is open. A red dot means an update is available. Click the button to review and install an update, or to check now. Saved timelines and settings stay in place. If you are on v1.0.56 or older, install the Windows setup ZIP once. If you are offline, the app opens normally.

[Maintainer release checklist](docs/publishing.md)

## If the HUD looks different

Open **Calibrate**, load a clear battle frame, and select **Auto calibrate…**. Check the proposed boxes before applying them, then use **Test readings**.

If a link won’t load, try a local video file instead.

[Version history](CHANGELOG.md)
