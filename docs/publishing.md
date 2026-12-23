# Publish an update

1. Bump `APP_VERSION` and update the changelog. Test and commit the exact build to publish. Get approval before pushing to GitHub.
2. Build both ZIPs from the same commit. For example, for 1.0.58:

   ```sh
   git archive --format=zip --prefix=BlueArchive-Timeline-Tool-v1.0.58/ \
     -o BlueArchive-Timeline-Tool-v1.0.58.zip HEAD app
   git archive --format=zip --prefix=BlueArchive-Timeline-Tool-v1.0.58/ \
     -o BlueArchive-Timeline-Tool-v1.0.58-Windows.zip HEAD
   ```

3. Create a GitHub Release tagged `v1.0.58` at that commit. Attach both ZIPs, then publish as the latest stable release. **BlueArchive-Timeline-Tool-v1.0.58.zip** is for in-app updates; keep it app-only for v1.0.57 compatibility. **BlueArchive-Timeline-Tool-v1.0.58-Windows.zip** includes the double-click launcher for a first install. GitHub's generated “Source code” archives are not used for in-app updates. Verify the latest release API lists the uploaded in-app asset with its SHA-256 digest.
4. On Windows, launch the previous updater-enabled ZIP, accept the new update, and verify the same desktop shortcut reopens the new version. Check a saved timeline and the existing OCR setup.

In-app updates reuse the existing Python environment and the original double-click launcher. If a release changes the Python dependencies, install that release ZIP and rerun the launcher once. An update writes to its own version folder, leaving the prior files, user profile and saved timelines in place. Keep the original extracted folder where it is. If the app cannot write there, extract a new release into a folder you own.
