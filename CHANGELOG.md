# Changelog

## v1.0.59

- Save new sessions in `Timeline Sessions` beside the launcher by default. Keep custom locations and leave existing sessions untouched.
- Show the installed version and red update dot in a read-only box, with a separate Refresh button on its right.

## v1.0.58

- Show the installed version at the top right and a red dot when a new release is available. Check on startup, every five minutes, or on demand.
- Accept release ZIPs with valid spaces in filenames and publish a separate in-app asset compatible with v1.0.57.

## v1.0.57

- Check for published updates when the Windows app opens. Install only when requested, verify the release ZIP, and try the new app before switching the launcher.

## v1.0.56

- Preserve a copied-card label when one flash hides the blue border and the same card’s border returns at payment. Ignore short click glows that do not follow the card edge.
- Recover zero-cost redraw shots when the count badge sits higher or an animation hides EMPTY. Track the original and copied card separately.
- Check the meter through effects before treating an unclear balance change as a new cast. Reject false pause-menu debits and repeat readings of the same cast only when the cards, meter, and frozen timer corroborate it.
- Show a taller, fixed card guide in Calibrate without changing the portrait-matching crop.

## v1.0.55

- Prompt for a readable split-cast portrait when multiple outgoing frames confirm the same face, even if bright hair lowers its clarity score. Works on saved sessions without changing cast detection.
- Highlight and scroll to the row reached by playback without changing the row being edited. Selecting a row while playing jumps to its cast time and keeps playing.

## v1.0.54

- Compare each close payment with the matching card price and two independent cost-bar readings. Two confirmed payments can stay separate when one price or clock read fails.
- Verify a split cast’s Charge/Shoot mode from clear earlier card art and its first refill, even in a short scan.
- Record the app version in new saved scan sessions.

## v1.0.53

- Click or drag the Timeline seek bar to jump anywhere in the analyzed range, during playback or while paused.

## v1.0.52

- Keep Timeline playback going to the end of the analyzed range, or the end of the video if no end was set.

## v1.0.51

- Keep two close paid casts separate when the live bar shows two stable drops and both cards leave, even if some price or meter digits are unreadable.
- Show a live elapsed timer during frame scanning and cast checks.

## v1.0.50

- Remove the comparison checkbox. Analyze runs once and still shows progress and elapsed time.
- Play a selected cast inline, starting five seconds earlier. The preview shows the row reached by the video timer, and still supports frame-by-frame inspection.

## v1.0.49

- Use confirmed cost-bar drops and recent card prices to resolve an unreadable cast slot or infer the count of a combined spend. Leave unknown names and order for review.
- Show frame-scan progress, followed by a separate cast-checking phase.
- Show analysis time and add an optional sequential comparison with the previous matching method using the same settings.

## v1.0.48

- Recover tightly spaced casts even if a card price cannot be read, when separate cost-bar drops, the meter number, and two card departures agree.
- Read several nearby clock frames so a missed timer reading does not block a verified split.

## v1.0.47

- Distinguish Charge from Shoot by the first card that refills the paying slot, including pauses and greyed-out redraws.
- Recheck outgoing portraits hidden by a cast effect before matching the returned card. This does not add or remove casts.

## v1.0.46

- Credit the card that spent cost and departed, not an abandoned hold.
- Recover rapid consecutive casts and use nearby source frames to split independently verified payments.
- Ignore high-meter display flashes when the hand and balance show no spend.

## v1.0.45

- Recover fast, confirmed paid casts when a pause or card overlay interrupts the cost reading.
- Match Charge/Shoot portraits independently of badge position and check the returning slot across a pause.

## v1.0.44

- Keep the Windows launcher at the top level and application files in `app/`.
- Separate stance actions from Charge/Shoot, including fully charged one-price cards.
- Keep manually confirmed special-card labels locally. Normal and active stance portraits are separate; individual actions still require frame evidence.
- Cross-check card price against signed cost changes and recover spends split by the zero-to-debt transition.

## v1.0.43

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

## v1.0.42

- **Video:** Choose a file or paste a link, set **Start** and **End**, then click **Analyze video**. The log can be expanded when needed; cancel is shown only while the app has a cancellable scan running.
- **Timeline:** **Next to review** jumps to the next flagged cast. Pink marks missing information; yellow marks a name or time to check. **Save row**, **Check row…**, and **Inspect frames…** stay next to the selected cast.
- **Row actions** contains naming, adding/removing rows, undo, cursor setup, and cost retry. **Export** contains CSV and plain text. **Open saved session…** and **Settings…** are always in the header.
- This is an interface-only update. The scan engine, saved session format, and export contents are unchanged. You can reopen an existing session without rescanning.

## v1.0.41

- When a pause hides the post-cast cost number, the app can still confirm the spend from a sustained meter drop together with the same selected card visibly releasing and then leaving its slot. The drop must agree with the card’s printed price.
- Selection, cancellation, a student dying, and effects that only flash across the meter are not enough to add a cast. The default remains 30 FPS and existing saved sessions are unchanged.

## v1.0.40

- A confirmed paid cast uses the visible card action when it can be linked to the same card. For cards queued through a pause, the displayed time can come from the last steady countdown tied to that card as play resumes. For ordinary play, a clear release and spent-card animation can supply the time. If neither cue is clear, the row keeps its cost-drop time; there is no fixed offset.
- The cost drop still confirms paid casts. Card selection, cancellation, or a student dying does not create a cast. Zero-cost actions still use their existing visual rules. Click a row to see the timing source; the original payment evidence is kept for checking cost and student identity.
- Analyze a new session to get the revised timing. The update does not overwrite edited sessions. Timeline column order and export format are unchanged.

## v1.0.39

- Battle times taken from a nearby frame are marked for a check against the actual cast time. The app also rechecks implausible timers and odd digits, and can recover white digits partly obscured by an animation.
- The timer is never moved by a fixed number of frames or rounded to the nearest clock tick. If the cast-frame timer still cannot be verified, it stays marked **Time unclear**. Existing sessions and manual edits are unchanged.

## v1.0.38

- After cast detection, blank and unclear battle countdowns get a focused second pass on the source timer crop. The app checks the timer digits around the cast with alternate contrast views. It does not interpolate a running countdown when the cast-frame digits cannot be corroborated.
- A verified stance activation is marked as copied only when the cyan card rails are corroborated at the card's observed position. A blue click ring at another height does not count.
- Existing sessions, student portrait matching, cast timestamps, and cost columns are unchanged. Run a new scan to use the revised detector.

## v1.0.37

- In replays with verified stance casts, the naming pass looks at a short run of frames around each cast and prefers a stable, clear view of the casting card over a crop obscured by a click or pause overlay.
- Normal and alternate stance portraits are learned separately. You can enter the same student name for both. Weak portrait suggestions still require review; the 90% automatic-match threshold is unchanged.
- The cast detector, default 30 FPS, timeline layout, and exported fields are unchanged. An existing edited session is not overwritten by a new scan.

## v1.0.36

- A blank battle-clock reading on a verified stance activation no longer automatically blocks later Rapid Fire casts. The app can corroborate an activation clock against nearby real reads; the blank field itself is not filled with a guessed time.
- Rejects the specific false debit pattern where the blue meter is visibly refilling, the same cards remain in hand, and only the displayed reading dips briefly around an already verified stance activation.
- This is a cast-detection fix. Student naming prompts and the Timeline layout are unchanged.

## v1.0.35

- The Timeline table displays **Cost** to one decimal place: 2.45 → 2.5 and 2.44 → 2.4. The underlying value, edit field and CSV/TXT exports keep their existing precision.
- Recognizes confirmed **Activate**, **Rapid Fire**, and **Deactivate** actions on the dual-price stance card seen in the Chesed replay. A zero-price action still requires card use; a mere selection, natural 30-second expiration, redraw animation, or debt repayment is not a cast. Name the original and alternate artwork the same student if prompted.
- Can recover signed paid debits in that stance sequence when the visible card and signed meter agree. **Cost** remains the balance before the cast, not its price.

## v1.0.34

- Rechecks rows with neither a readable cost nor an identified card. If clear frames show the same cards and a steadily filling meter on both sides of a flash, it removes the false row. Unnamed casts with evidence of a real spend are still kept.
- New scans default to 30 FPS. The first launch moves the previous 20 FPS default to 30 FPS; the FPS selector remains adjustable.

## v1.0.33

- Paid charge actions now display as **Charge** or **Shoot**, without charge numbers. This also applies to saved sessions and new CSV or text exports. Cast detection and negative cost handling are unchanged.

## v1.0.32

- Reads the orange cost meter as a negative balance. The minus sign corroborates the orange meter when a real spend pushes the balance negative. Repayment moves toward zero and does not count as a cast. Details can show the balance after a confirmed spend.
- Can distinguish charging from shooting on supported dual-cost card art when the card transition is clear. The app checks whether the same card returns after it was used; printed prices by themselves do not identify the action. Unclear modes are not guessed.
- The timeline and exports keep the same columns. A verified mode is shown beside the student's name.

## v1.0.31

- Recovers some paid casts whose cost drop is hidden by the pause menu. It compares the visible meter before and after, checks the card's printed price and battle clock, and verifies that the selected card actually leaves its slot. A pause or an icon swap alone does not add a row.
- Keeps a payment separate from a second card cast immediately after resuming. Card price remains separate from the estimated pre-cast cost balance.

## v1.0.30

- The fresh-scan naming wizard offers clear, colorful views first and skips a card covered by an overlay when it has no usable view. It keeps readable gray cards as a fallback. A clear view of the same cast is used for both the displayed picture and the reference.
- A name confirmed on a clear card can still fill earlier and later matching rows. The timeline’s cast detection and exported columns are unchanged.

## v1.0.29

- A verified one-time zero-price opener and a nearby paid cast can now appear as two rows. The app cross-checks each card slot separately and does not count a new card appearing as a cast. The printed card price and blue meter balance remain separate.

- The naming wizard no longer stops after six names. It keeps asking about distinct, usable art from detected paid casts. Known cards reuse their name; ambiguous repeats can stay in Timeline for review. **Skip similar** and **Show timeline** still work.
- You can enter the same student name for different card art. The app remembers the new appearance alongside the original and still exports the student name. An icon change alone never adds a row.

## v1.0.28

- Recover a paid cast just after unpausing when the quick bar reading misses the debit. The app checks that the actual fill edge stays down, the selected card leaves its slot, and the battle HUD is continuous.
- For these recovered casts, the app checks a few extra frames for the card’s top-left price. When readable and consistent with the debit, the price appears in Details, separate from **Cost before cast** (the blue meter balance). The app does not require exact equality between the price and meter change.

## v1.0.27

- On a fresh scan, the app asks you to name each distinct redraw icon once after the paid-card naming step. The redraw name is optional and separate from the paid card; **Skip** leaves the paid name in place. The manual **Name redraw icon…** button remains available.
- Better recovery of an already-confirmed automatic cast when only its card briefly shows EMPTY. When the printed price can be read reliably, it is shown separately from the estimated pre-cast meter balance. An automatic selection is not itself a cast.
- A new card that becomes selected exactly on a distinct second debit can be recorded even in a rapid pair. The app still requires a sustained meter drop and a confirmed release from a different lane.
- The blank-cost retry can use nearby consistent bar geometry corroborated by a readable cost digit, rather than leaving the field blank when the current digit is obscured.

## v1.0.26

- A paid card that starts a redraw has its own naming prompt, independent of the free card's artwork. A dim transition picture is not used as a first naming prompt when a better card can be reviewed.
- Select a free cast in Timeline and click **Name redraw icon…** to see its card and give it a name. The app reuses that label for matching redraw artwork in the same session. The name can be the same as the paid student name or different. It does not train the paid portrait matcher or rename any paid row.
- The charge counter is tracked per card lane, so a cast in another lane does not use up a redraw charge. The sequence does not have to be played back-to-back.

## v1.0.25

- **Zero-cost redraws:** after a paid skill replaces its card with a zero-cost x3 card, the app records each confirmed spend as use 1/3, 2/3, or 3/3. The card appearing, the counter staying the same, and canceled selections are not uses. The last shot needs the card to empty out and a different card to replace it.
- The separate redraw check does not change normal paid-cast detection, copied-card labels, or the existing student match threshold. **Cost before cast** is still the blue meter balance, not the card price. If the originating paid card has a verified student name, its free follow-ups reuse that name instead of treating the changed artwork as a new student.
- For best results, include the original paid cast and the full charged sequence, and keep the card HUD visible. This release does not add support for two-price cards, or for zero-cost cards with no use counter.

## v1.0.24

- The app fills the student name automatically when the casting portrait matches at **90% or higher**. Below 90%, a candidate stays yellow and out of the exports until you confirm it. If no credible image can be linked to the cast, the name stays blank.
- The score measures picture similarity, not guaranteed correctness. Existing saved and manually edited names stay as they are; rescan to apply the new rule to every cast.

## v1.0.23

- Your first label confirms the **student**, not one permanent image. If the first crop is dim or partly covered, the app checks other views of that same verified card and uses a clearer reference. It prefers an unobstructed color portrait; a sharper grayscale portrait can take priority over a weak, barely colored crop. A better color reference can replace it later when you confirm that student's name.
- The app checks that nearby pictures still show the same card, not another card in the hand or an incoming replacement. Yellow suggestions are never used to train references unless you explicitly confirm the name. Existing saved names, cast times, cost and copy labels are not rewritten.

## v1.0.22

- An uncertain portrait now shows its highest-scoring student and similarity in yellow, for example **Mari? · 63.4%**. Select the row and click the proposed name to confirm it, or enter the correct name yourself. A suggestion is not a confirmed Student value and stays blank in CSV/text exports until you confirm it.
- Match percentages describe image similarity, not the likelihood that a name is correct. In this version, close ties and likely casting cards could still require review regardless of the displayed score. With no credible outgoing-card evidence or readable portrait, the name stays blank rather than borrowing another card.

## v1.0.21

- **Focused self-check:** after the scan, the app retries only rows missing a battle clock, pre-cast cost, or an enabled cursor with a usable template. It decodes short windows around those casts, inside the chosen range and neighboring paid events. Notes, optional copy prices, and disabled or unconfigured cursor tracking don't trigger a retry.
- With a local review video and student labels, **unnamed students** get one more look around their casts after the initial matching. For a video link, **Import URL once** (or choose the local recording) to make original frames available for that extra step. This does not download the video again.
- Both retries are fill-only. They keep recorded cast times, already-filled cells, used skills and copy labels the same. Unclear fields stay for review rather than being guessed.

## v1.0.20

- When the first images do not give a clear name, the app follows the **outgoing card** after payment. There is no fixed number of retry frames. It stops when the card is replaced, the track can no longer be verified, the next cast starts, or the selected video range ends.
- A pause or brief flash can delay the card leaving the slot. A linked, clearer portrait can identify the student without changing the cast time, the meter balance, or the copied-card label. This check does not add cast rows or overwrite a confirmed student.

## v1.0.19

- **Copied cards:** a cast with a verified copy frame appears as, for example, **Mari (c)** in the Timeline and Student exports. A card changing into a copy is not itself a cast. The copy label comes from stable border evidence on the casting card, not just the discounted price badge or the student name.
- **Pause menus:** the scanner can follow the same visibly selected card back to an uncovered portrait. It does not train on a pause overlay as though it were a student. A student stays blank if the match is uncertain.
- **Fast casts:** a different selected card following a confirmed cast can qualify without the usual spacing only with a verified meter drop. In some cases the app can use a single clearly departing card to recover the student slot without adding another row.
- **Cost before cast** still means the blue-bar balance. A readable copied-card badge is shown separately in row review, when available. Generic zero-cost casts, redraws, and two-price cards have not been added in this update.
