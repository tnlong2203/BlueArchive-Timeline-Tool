# Blue Archive Timeline v1.0.43

A local Python tool for finding **candidate EX skill casts** in Blue Archive recordings. Use a local video or a supported public URL (YouTube/Bilibili when yt-dlp can access the video). No game access, mouse control, cloud OCR, or uploads are involved.

## What changed in v1.0.43

- In **Calibrate**, load a clear battle frame with all three skill cards sitting
  in their slots, then click **Auto calibrate…**. Review the boxes for the
  battle clock, cost number/bar and skill cards, and click **Apply selected**.
  Cancel or uncheck any group to keep its current calibration.
- Video resolution is already normalized. Auto calibration is useful when
  the HUD itself moved or changed size. If the gameplay is heavily cropped or
  surrounded by overlays, use **Set gameplay crop** first. Pick another frame
  or draw any undetected region manually. Use **Test readings** before scanning.
- This updates the current local profile only. It does not change cursor
  calibration, the output coordinate resolution, or saved timelines.

## What changed in v1.0.42

- **Video:** Choose a file or paste a link, set **Start** and **End**, then click **Analyze video**. The log can be expanded when needed; cancel is shown only while the app has a cancellable scan running.
- **Timeline:** **Next to review** jumps to the next flagged cast. Pink marks missing information; yellow marks a name or time to check. **Save row**, **Check row…**, and **Inspect frames…** stay next to the selected cast.
- **Row actions** contains naming, adding/removing rows, undo, cursor setup, and cost retry. **Export** contains CSV and plain text. **Open saved session…** and **Settings…** are always in the header.
- This is an interface-only update. The scan engine, saved session format, and export contents are unchanged. You can reopen an existing session without rescanning.

### Dùng nhanh

1. Mở **Start Blue Archive Timeline.bat**. Chọn **Choose file…** hoặc dán link video, nhập **Start** và **End**, rồi bấm **Analyze video**.
2. Trong **Timeline**, bấm **Next to review** để đến dòng cần kiểm tra. Sửa thông tin rồi bấm **Save row**. Bấm **Inspect frames…** nếu cần xem các khung hình lân cận.
3. Bấm **Export** để xuất CSV hoặc file chữ. Muốn mở lại kết quả cũ, bấm **Open saved session…** và chọn thư mục phiên đã lưu. Không cần quét lại.

## What changed in v1.0.41

- When a pause hides the post-cast cost number, the app can still confirm the spend from a sustained meter drop together with the same selected card visibly releasing and then leaving its slot. The drop must agree with the card’s printed price.
- Selection, cancellation, a student dying, and effects that only flash across the meter are not enough to add a cast. The default remains 30 FPS and existing saved sessions are unchanged.

## What changed in v1.0.40

- A confirmed paid cast uses the visible card action when it can be linked to the same card. For cards queued through a pause, the displayed time can come from the last steady countdown tied to that card as play resumes. For ordinary play, a clear release and spent-card animation can supply the time. If neither cue is clear, the row keeps its cost-drop time; there is no fixed offset.
- The cost drop still confirms paid casts. Card selection, cancellation, or a student dying does not create a cast. Zero-cost actions still use their existing visual rules. Click a row to see the timing source; the original payment evidence is kept for checking cost and student identity.
- Analyze a new session to get the revised timing. The update does not overwrite edited sessions. Timeline column order and export format are unchanged.

## What changed in v1.0.39

- Battle times taken from a nearby frame are marked for a check against the actual cast time. The app also rechecks implausible timers and odd digits, and can recover white digits partly obscured by an animation.
- The timer is never moved by a fixed number of frames or rounded to the nearest clock tick. If the cast-frame timer still cannot be verified, it stays marked **Time unclear**. Existing sessions and manual edits are unchanged.

## What changed in v1.0.38

- After cast detection, blank and unclear battle countdowns get a focused second pass on the source timer crop. The app checks the timer digits around the cast with alternate contrast views. It does not interpolate a running countdown when the cast-frame digits cannot be corroborated.
- A verified stance activation is marked as copied only when the cyan card rails are corroborated at the card's observed position. A blue click ring at another height does not count.
- Existing sessions, student portrait matching, cast timestamps, and cost columns are unchanged. Run a new scan to use the revised detector.

## What changed in v1.0.37

- In replays with verified stance casts, the naming pass looks at a short run of frames around each cast and prefers a stable, clear view of the casting card over a crop obscured by a click or pause overlay.
- Normal and alternate stance portraits are learned separately. You can enter the same student name for both. Weak portrait suggestions still require review; the 90% automatic-match threshold is unchanged.
- The cast detector, default 30 FPS, timeline layout, and exported fields are unchanged. An existing edited session is not overwritten by a new scan.

## What changed in v1.0.36

- A blank battle-clock reading on a verified stance activation no longer automatically blocks later Rapid Fire casts. The app can corroborate an activation clock against nearby real reads; the blank field itself is not filled with a guessed time.
- Rejects the specific false debit pattern where the blue meter is visibly refilling, the same cards remain in hand, and only the displayed reading dips briefly around an already verified stance activation.
- This is a cast-detection fix. Student naming prompts and the Timeline layout are unchanged.

## What changed in v1.0.35

- The Timeline table displays **Cost** to one decimal place: 2.45 → 2.5 and 2.44 → 2.4. The underlying value, edit field and CSV/TXT exports keep their existing precision.
- Recognizes confirmed **Activate**, **Rapid Fire**, and **Deactivate** actions on the dual-price stance card seen in the Chesed replay. A zero-price action still requires card use; a mere selection, natural 30-second expiration, redraw animation, or debt repayment is not a cast. Name the original and alternate artwork the same student if prompted.
- Can recover signed paid debits in that stance sequence when the visible card and signed meter agree. **Cost** remains the balance before the cast, not its price.

## What changed in v1.0.34

- Rechecks rows with neither a readable cost nor an identified card. If clear frames show the same cards and a steadily filling meter on both sides of a flash, it removes the false row. Unnamed casts with evidence of a real spend are still kept.
- New scans default to 30 FPS. The first launch moves the previous 20 FPS default to 30 FPS; the FPS selector remains adjustable.

## What changed in v1.0.33

- Paid charge actions now display as **Charge** or **Shoot**, without charge numbers. This also applies to saved sessions and new CSV or text exports. Cast detection and negative cost handling are unchanged.

## What changed in v1.0.32

- Reads the orange cost meter as a negative balance. The minus sign corroborates the orange meter when a real spend pushes the balance negative. Repayment moves toward zero and does not count as a cast. Details can show the balance after a confirmed spend.
- Can distinguish charging from shooting on supported dual-cost card art when the card transition is clear. The app checks whether the same card returns after it was used; printed prices by themselves do not identify the action. Unclear modes are not guessed.
- The timeline and exports keep the same columns. A verified mode is shown beside the student's name.

## What changed in v1.0.31

- Recovers some paid casts whose cost drop is hidden by the pause menu. It compares the visible meter before and after, checks the card's printed price and battle clock, and verifies that the selected card actually leaves its slot. A pause or an icon swap alone does not add a row.
- Keeps a payment separate from a second card cast immediately after resuming. Card price remains separate from the estimated pre-cast cost balance.

## What changed in v1.0.30

- The fresh-scan naming wizard offers clear, colorful views first and skips a card covered by an overlay when it has no usable view. It keeps readable gray cards as a fallback. A clear view of the same cast is used for both the displayed picture and the reference.
- A name confirmed on a clear card can still fill earlier and later matching rows. The timeline’s cast detection and exported columns are unchanged.

## What changed in v1.0.29

- A verified one-time zero-price opener and a nearby paid cast can now appear as two rows. The app cross-checks each card slot separately and does not count a new card appearing as a cast. The printed card price and blue meter balance remain separate.

- The naming wizard no longer stops after six names. It keeps asking about distinct, usable art from detected paid casts. Known cards reuse their name; ambiguous repeats can stay in Timeline for review. **Skip similar** and **Show timeline** still work.
- You can enter the same student name for different card art. The app remembers the new appearance alongside the original and still exports the student name. An icon change alone never adds a row.

## What changed in v1.0.28

- Recover a paid cast just after unpausing when the quick bar reading misses the debit. The app checks that the actual fill edge stays down, the selected card leaves its slot, and the battle HUD is continuous.
- For these recovered casts, the app checks a few extra frames for the card’s top-left price. When readable and consistent with the debit, the price appears in Details, separate from **Cost before cast** (the blue meter balance). The app does not require exact equality between the price and meter change.

## What changed in v1.0.27

- On a fresh scan, the app asks you to name each distinct redraw icon once after the paid-card naming step. The redraw name is optional and separate from the paid card; **Skip** leaves the paid name in place. The manual **Name redraw icon…** button remains available.
- Better recovery of an already-confirmed automatic cast when only its card briefly shows EMPTY. When the printed price can be read reliably, it is shown separately from the estimated pre-cast meter balance. An automatic selection is not itself a cast.
- A new card that becomes selected exactly on a distinct second debit can be recorded even in a rapid pair. The app still requires a sustained meter drop and a confirmed release from a different lane.
- The blank-cost retry can use nearby consistent bar geometry corroborated by a readable cost digit, rather than leaving the field blank when the current digit is obscured.

## What changed in v1.0.26

- A paid card that starts a redraw has its own naming prompt, independent of the free card's artwork. A dim transition picture is not used as a first naming prompt when a better card can be reviewed.
- Select a free cast in Timeline and click **Name redraw icon…** to see its card and give it a name. The app reuses that label for matching redraw artwork in the same session. The name can be the same as the paid student name or different. It does not train the paid portrait matcher or rename any paid row.
- The charge counter is tracked per card lane, so a cast in another lane does not use up a redraw charge. The sequence does not have to be played back-to-back.

## What changed in v1.0.25

- **Zero-cost redraws:** after a paid skill replaces its card with a zero-cost x3 card, the app records each confirmed spend as use 1/3, 2/3, or 3/3. The card appearing, the counter staying the same, and canceled selections are not uses. The last shot needs the card to empty out and a different card to replace it.
- The separate redraw check does not change normal paid-cast detection, copied-card labels, or the existing student match threshold. **Cost before cast** is still the blue meter balance, not the card price. If the originating paid card has a verified student name, its free follow-ups reuse that name instead of treating the changed artwork as a new student.
- For best results, include the original paid cast and the full charged sequence, and keep the card HUD visible. This release does not add support for two-price cards, or for zero-cost cards with no use counter.

## What changed in v1.0.24

- The app fills the student name automatically when the casting portrait matches at **90% or higher**. Below 90%, a candidate stays yellow and out of the exports until you confirm it. If no credible image can be linked to the cast, the name stays blank.
- The score measures picture similarity, not guaranteed correctness. Existing saved and manually edited names stay as they are; rescan to apply the new rule to every cast.

## What changed in v1.0.23

- Your first label confirms the **student**, not one permanent image. If the first crop is dim or partly covered, the app checks other views of that same verified card and uses a clearer reference. It prefers an unobstructed color portrait; a sharper grayscale portrait can take priority over a weak, barely colored crop. A better color reference can replace it later when you confirm that student's name.
- The app checks that nearby pictures still show the same card, not another card in the hand or an incoming replacement. Yellow suggestions are never used to train references unless you explicitly confirm the name. Existing saved names, cast times, cost and copy labels are not rewritten.

## What changed in v1.0.22

- An uncertain portrait now shows its highest-scoring student and similarity in yellow, for example **Mari? · 63.4%**. Select the row and click the proposed name to confirm it, or enter the correct name yourself. A suggestion is not a confirmed Student value and stays blank in CSV/text exports until you confirm it.
- Match percentages describe image similarity, not the likelihood that a name is correct. In this version, close ties and likely casting cards could still require review regardless of the displayed score. With no credible outgoing-card evidence or readable portrait, the name stays blank rather than borrowing another card.

## What changed in v1.0.21

- **Focused self-check:** after the scan, the app retries only rows missing a battle clock, pre-cast cost, or an enabled cursor with a usable template. It decodes short windows around those casts, inside the chosen range and neighboring paid events. Notes, optional copy prices, and disabled or unconfigured cursor tracking don't trigger a retry.
- With a local review video and student labels, **unnamed students** get one more look around their casts after the initial matching. For a video link, **Import URL once** (or choose the local recording) to make original frames available for that extra step. This does not download the video again.
- Both retries are fill-only. They keep recorded cast times, already-filled cells, used skills and copy labels the same. Unclear fields stay for review rather than being guessed.

## What changed in v1.0.20

- When the first images do not give a clear name, the app follows the **outgoing card** after payment. There is no fixed number of retry frames. It stops when the card is replaced, the track can no longer be verified, the next cast starts, or the selected video range ends.
- A pause or brief flash can delay the card leaving the slot. A linked, clearer portrait can identify the student without changing the cast time, the meter balance, or the copied-card label. This check does not add cast rows or overwrite a confirmed student.

## What changed in v1.0.19

- **Copied cards:** a cast with a verified copy frame appears as, for example, **Mari (c)** in the Timeline and Student exports. A card changing into a copy is not itself a cast. The copy label comes from stable border evidence on the casting card, not just the discounted price badge or the student name.
- **Pause menus:** the scanner can follow the same visibly selected card back to an uncovered portrait. It does not train on a pause overlay as though it were a student. A student stays blank if the match is uncertain.
- **Fast casts:** a different selected card following a confirmed cast can qualify without the usual spacing only with a verified meter drop. In some cases the app can use a single clearly departing card to recover the student slot without adding another row.
- **Cost before cast** still means the blue-bar balance. A readable copied-card badge is shown separately in row review, when available. Generic zero-cost casts, redraws, and two-price cards have not been added in this update.

## Start on Windows

**Upgrading from an older version?** Extract v1.0.43 to a new folder and run the new batch file once. It creates or updates the **Blue Archive Timeline** shortcut to open this version. Your settings, saved sessions, and cursor calibration carry over.

1. Extract the ZIP into an ordinary folder.
2. Double-click **Start Blue Archive Timeline.bat**. On first run it uses [WinGet (Microsoft App Installer)](https://learn.microsoft.com/en-us/windows/package-manager/winget/) to install missing 64-bit Python 3.13, FFmpeg Essentials, and Tesseract OCR, then installs the app's Python packages and opens the app in a separate window. The setup terminal closes on its own when launched from Explorer. If you ran it from a terminal you already had open, you can close that terminal after the app appears. Next time use **Blue Archive Timeline** on your desktop. If the desktop is blocked, look for **Open Blue Archive Timeline** in the extracted folder instead. Keep that folder in place. The shortcut does not run setup or open a terminal; this is not a standalone offline EXE. Internet is needed for missing pieces. Windows may show a normal permission prompt only if Tesseract needs installing. If it is already installed, the launcher looks in PATH, standard folders and Windows registration. If it still can’t find the executable, select your existing `tesseract.exe` in the file picker. The app includes a licensed English OCR model as a fallback; it does not change your Tesseract installation or system settings. Subsequent launches reuse working tools and the Python environment; nothing is automatically upgraded.
3. If Windows says WinGet is missing, install or update [Microsoft App Installer](https://apps.microsoft.com/detail/9nblggh4nns1) and rerun the launcher. If your PC blocks automatic installs, install [64-bit Python 3.11–3.14 with Tcl/Tk](https://www.python.org/downloads/windows/), [FFmpeg](https://ffmpeg.org/download.html), and [Tesseract with English data](https://tesseract-ocr.github.io/tessdoc/Installation.html) through your usual approved method, then rerun the launcher. No Windows security settings are changed by the launcher. YouTube may still require [Deno](https://docs.deno.com/runtime/getting_started/installation/) or Node.js for [yt-dlp](https://github.com/yt-dlp/yt-dlp); local files do not. You can use **Settings → Import URL once** to download an accessible public video and reuse the local copy.
4. In **Video**, select a file or paste a link, enter the **Start** and **End** times (for example 0:33 to 4:20), and press **Analyze video**. Uncheck **Track cursor** if pointer coordinates are not needed. Leave the end blank to scan through the last frame, or click **Use whole video** to reset the range. The last range is remembered. Links may download the full source file before scanning only the selected interval; loading a local file skips downloading. **Cancel analysis** stops the current scan and discards its unfinished output, without touching earlier sessions. Display resolution, scan sampling rate and save folder are in **Settings**. **CPU workers (OCR)** lets the app read several HUD crops in parallel. Leave it on **Auto**, choose **4** to use more CPU, or choose **1** if you want less load. This does not change which video frames are checked, and no GPU is needed. **Max cost** defaults to **Auto**; choose **10**, **10.5** or **11** if you know the cap. If you calibrate the meter yourself, include the whole bar and its slashes, including any part beyond 10. In **Calibrate**, load a frame or screenshot; hold **Ctrl** and scroll over the left preview to zoom, middle-drag to pan, or press **Fit frame** to reset. drag boxes to adjust HUD regions, click **Label card** to attach a student name, or choose **Cursor template**, drag around it and click the tip. **Test readings** checks one frame without calling it a cast.
5. After scanning and **before the table opens**, **Name the student** shows unknown skill-card portraits. When the app identifies the casting card, only that card is shown, including its border and badge. Enter the student’s name including the outfit variant and click **Save name**. If the app picked the wrong card, click **Change card** to see all three. If the casting card is unclear, choose from the available portraits. EMPTY slots and invisible portraits are not shown as naming prompts. The cast stays in the timeline with Student blank. Color and greyed-out views can share one name; the app fills strong matches within the same video. After a confirmed cast, it checks a few frames just before payment for the selected card’s red Cancel strip and the clearest available portrait. This can identify a card that remains grey in its slot briefly after use. Likely repeats that are too uncertain to fill automatically go to the timeline as **Review**, not another naming popup. Select the row and click a suggested name to confirm it, or enter a different name. **Skip similar** skips matching icons for this pass; **Show timeline** lets you finish later. Rows with an uncertain casting card are left blank instead of prompting one by one. Select such a row and choose **Row actions → Name students…** to review it individually.
6. In **Timeline**, select a row to see its cast frame. Click that image to open the frame viewer. Use **Left/Right** to step through the original video at the session’s sample rate. You can go past the analyzed range, all the way to the start or end of the video. The viewer reads more frames on demand without saving extra images. Use **← 10 frames** or **10 frames →** (also **Shift + Left/Right**) to jump farther. Use **Back to cast** to return to the selected event, **Ctrl + scroll** to zoom, and **Esc** to close. Zoom stays in place while you step. If the source was moved or the session was copied from another computer, use **Choose video…** and pick the original recording; no rescan is needed. If you scanned a public URL directly, use **Load source link** to import a local copy for review, or choose the file yourself. Without the original, the viewer can only show evidence that was saved during the scan. **Row actions → Name students…** rechecks blank students from saved cast frames, then reopens the naming prompt. Try it in an existing session before rescanning. It leaves already named students alone. **Row actions → Set up cursor…** opens calibration from the selected cast. Draw a tight box around the visible pointer, then click its tip. Saving from this shortcut checks all blank cursor rows against their saved cast frames. Existing coordinates are kept. New scans use the saved template too. To correct a single row, type its **Cursor (X, Y)** value, then click **Save row**. Use **Row actions → Fill missing costs…** to retry blank balances using already-saved pre-cast images, without rescanning or overwriting existing values. The app checks up to three frames before and three after a cast when readings are missing and automatically retries unreadable costs from the saved pre-cast image. Portrait matching can pick up a card that leaves before payment, then confirm it with a sustained cost drop nearby. It also looks for a clear moment after the drop when effects briefly obscure the hand. A card change alone does not create a row, and clear cost drops without a definite card still appear with Student blank. A change in the meter’s blue shade or glow while it is filling is not a cast. If a brief color change precedes a confirmed spend, the app uses the later real drop rather than discarding both. Older saved timelines are not rewritten; rescan the clip to apply the detection change. It still compares face detail for gray or moving portraits and leaves uncertain names blank. If a field still needs review, the row is red. Select it, edit the missing field, and click **Save row**; complete rows return to the normal color. Card numbers are used internally to match students and are not exported. Notes are optional. Use **Row actions → Remove selected row** for a false cast. This changes only the edited timeline, not the original scan or its images. **Undo removal** (also in **Row actions**) restores the last removed row while the session is open. Use **Export → CSV spreadsheet…** for the latest edits, or **Export → Plain text…** to choose which columns to include in a compact, aligned UTF-8 text file with one cast per line and no header. Times have leading zeroes (for example, `09:55.767`) and cost uses two decimal places. A monospaced font keeps the columns aligned. The session folder keeps the scan data, the first generated table, and the fallback HTML reviewer.

7. Select a cast and click **Check row…**. **This row** compares your current entries with the frames right around that cast, even before you save. **Possible missed casts** looks for additional sustained cost drops from the previous row to the next row. The previous, selected and next casts are matched to your existing timeline and not suggested again; previously removed detections stay removed. At a timeline edge without a neighboring row, the search extends up to five seconds on that side and stays inside the original scan range when known. Use **Choose video…** if the source moved, or **Load source link** to load the linked recording once. Possible missed casts have a preview and a **Copy candidate time** button. Confirm a candidate before adding a row. This check never changes the timeline or runs a full-video rescan.

The app keeps settings, the reusable Python environment, and the cursor template under Local AppData on Windows. Student portraits are kept only for the current video and are cleared when you switch videos or close the app. The names already written to previous timelines are kept. When reopening a saved session, confirmed labels can be relearned from its existing cast evidence without saving a new set of portrait files. The app removes its own older saved portrait samples from previous versions. It creates a fresh timestamped folder for each scan. On Linux/macOS, install Python/Tk, use a virtual environment with requirements.txt, and run blue_archive_timeline.py using that environment.

## How to read the output

- **Battle time:** top-right countdown read by OCR, distinct from the video timestamp. If the cast-frame clock is unreadable, a before-frame reading is marked as such. Cast timing is limited by the source and scan rate (30 frames/s by default).
- **Cost before:** meter balance just before the cast. The scanner measures the spacing of the visible slashes in the meter and uses it to estimate the fractional fill at the bright edge. The reader also compensates when the pause screen uniformly dims the visible meter. The whole HUD digit cross-checks the estimate. It can use adjacent pre-cast frames when the meter is briefly obscured. An unreadable bar remains blank rather than being treated as zero. Two decimal places do not imply hundredth-unit accuracy. The raw drop is a separate estimate, not the official skill cost.
- **Student:** a card leaving the queue is matched to a labeled portrait. Unrecognized icons are shown before the table. If evidence is missing, or you skip the prompt, the name can stay blank. Older portrait profiles still work; skill names are not exported.
- **Cursor (X, Y):** visible pointer tip from a template match, never a guessed target. Without a cursor template or a confident match on the cast frame, coordinates stay blank. The origin is the top-left of the configured gameplay picture. At the default 1920×1080, (0, 0) is the top-left and (1919, 1079) is the bottom-right. Change output_size in config.json for other coordinates.
- **Notes:** select a cast, enter a note in **Notes**, and click **Save row**. Your note stays with the saved session and is included when you export CSV. **Time unclear** stays a separate checkbox; it's the only automatic note and is shown alongside any text you type.
- **Candidates need review.** Cost changes, cuts, HUD animations, tightly spaced casts, and unreadable or moving cards can lead to false positives or missed casts. This is an editable first pass, not a complete-rotation guarantee.

## Calibrate the HUD, portraits, and cursor

The starter profile matches the supplied 1057×596 screenshot. HUD boxes are in analysis_size pixels, not output_size pixels. Set viewport to [x, y, width, height] as fractions of the video if it has side panels or black bars. The frame command saves a normalized image you can open in Paint to measure the HUD rectangles. The inspect command checks one still without claiming it was a cast.

Example commands in Windows Command Prompt after setup:

    .venv\Scripts\python.exe timeline.py inspect "clip.mp4" --at 0:39
    .venv\Scripts\python.exe timeline.py frame "clip.mp4" --at 0:39 --out hud.png
    .venv\Scripts\python.exe timeline.py register "clip.mp4" --at 0:39 --slot 2 --student "Student (variant)"
    .venv\Scripts\python.exe timeline.py cursor hud.png --box 510 292 19 22 --hotspot 2 2
    .venv\Scripts\python.exe timeline.py analyze "replay.mp4" --start 0:33 --end 4:20 --out results-replay

- In the standalone CLI, register a clear image of each student's EX card from any visible slot (1 is the leftmost). Add another template if a gray/dimmed card looks different enough to prevent a match. You can use a screenshot directly instead of a video by omitting --at. Names and template paths are stored in config.json.
- The cursor rectangle above is only an example. Crop the actual pointer tightly from a normalized frame; hotspot is the tip offset within that crop. Try inspect on frames with and without the pointer. The default search covers the full gameplay frame. Older default profiles upgrade automatically; explicitly customized search boxes are preserved. Use the same cursor style as the recording.
- Use --config other.json before the command to keep a different layout or roster. On Linux/macOS, create a Python virtual environment and install requirements.txt; substitute that environment's python in the commands.

## Verification

The automated suite covers timer parsing, cost estimation, cursor detection/scaling, an end-to-end generated MP4, desktop calibration and review/edit/export, naming and reusing shifted icons before table generation, raised card detection, and launching a scan from the desktop interface. Run python -m unittest discover -s tests -v. The desktop tests need a graphical display; the MP4 test needs FFmpeg, Tesseract, and Arial on Windows or DejaVu Sans on Linux. The interface was tested under Linux/virtual display, not on a Windows machine. This ZIP contains the desktop app and double-click launcher, not an offline installer. Windows install and shortcut calls are tested with simulations; a native Windows first install was not run.
