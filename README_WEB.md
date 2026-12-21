# Commission Tracker as a web page (GitHub Pages)

The same app runs **inside the browser** (stlite = Streamlit + Python in WebAssembly). There is no server. Works in Chrome / Edge / Safari on Mac and Windows.
First start takes 10-30 s (Python and pandas are downloaded once, then cached).

## Publish
1. Run `python make_public.py` -> rebuilds `index.html` and writes the code-only package to `dist/commission-tracker-web/` (and a .zip).
2. Upload the contents of that folder to the separate PUBLIC repository. Never publish this repository: its tests and history hold real data.
3. GitHub -> Settings -> Pages -> Source: "Deploy from a branch", branch `main`, folder `/ (root)`.
4. The address is `https://<user>.github.io/<repo>/`.

## Box app settings (Developer Console -> your app -> Configuration)
- **OAuth 2.0 Redirect URI:** `https://<user>.github.io/<repo>/`  (exactly this, with the trailing slash; keep `http://localhost:8501` for the desktop build)
- **CORS Domains:** `https://<user>.github.io`  (origin only - no path). Without it the browser blocks every call to Box.
- Scopes: read and write all files and folders. The app must be authorized by the Box admin.

## First use on a browser
1. Open the page, paste the Client Secret once (kept in this browser's localStorage).
2. "Sign in with Box" -> sign in -> Grant access -> you land back on the page.
3. Data, history, settings and notes come from / go to the four Box folders. History and the sign-in are kept in the browser (IndexedDB);
   the history is also backed up to Box, so clearing the browser data only means signing in again.

## Notes
- Each person signs in with their own Box account (permissions are theirs). Nothing is stored on any server.
- Changes are sent to Box at the end of every action (no background thread in the browser). If Box cannot be reached a warning is shown.
- "Forget the Box secret" (bottom right of the page) removes the secret from this browser.
- Updating the app: change the code, run `python make_public.py`, commit, and upload the new package to the public repository.
