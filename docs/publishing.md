# Publish an update

1. Bump `APP_VERSION` and update the changelog. Test and commit the exact build to publish. Get approval before pushing to GitHub.
2. Build the named ZIP from that commit. For example, for 1.0.57:

   ```sh
   git archive --format=zip --prefix=BlueArchive-Timeline-Tool-v1.0.57/ \
     -o BlueArchive-Timeline-Tool-v1.0.57.zip HEAD
   ```

3. Create a GitHub Release tagged `v1.0.57` at that commit. Attach **BlueArchive-Timeline-Tool-v1.0.57.zip** to the draft, then publish it as the latest stable release. GitHub's generated “Source code” archives, tags alone, and unpublished builds are not offered as in-app updates. Confirm the latest release API lists the uploaded asset with its SHA-256 digest.
4. On Windows, launch the previous updater-enabled ZIP, accept the new update, and verify the same desktop shortcut reopens the new version. Check a saved timeline and the existing OCR setup.

In-app updates reuse the existing Python environment and the original double-click launcher. If a release changes the Python dependencies, install that release ZIP and rerun the launcher once. An update writes to its own version folder, leaving the prior files, user profile and saved timelines in place. Keep the original extracted folder where it is. If the app cannot write there, extract a new release into a folder you own.
