Put your Google OAuth files here. This folder is git-ignored.

client_secret.json  - the "Desktop app" OAuth client JSON from Google Cloud Console.
                      Needed once, for the first sign-in.
token.json          - created automatically after the first sign-in. Delete it to force a
                      fresh sign-in (apps left in "Testing" mode expire it after 7 days).

One-time setup, ~5 minutes:

1. https://console.cloud.google.com -> New Project (any name, e.g. "shorts-studio").
2. APIs & Services -> Library -> search "YouTube Data API v3" -> Enable.
3. APIs & Services -> OAuth consent screen -> External -> fill app name + your email
   -> save. Keep it in "Testing" and add your own Google account under "Test users".
4. APIs & Services -> Credentials -> Create credentials -> OAuth client ID
   -> Application type: "Desktop app" -> Create.
5. Download the JSON (the download icon on that row) and save it here as
   client_secret.json  (the exact name matters).

Then, from the project folder:

   .\.venv\Scripts\python.exe run.py upload --file out\<video>.mp4 --privacy private

A browser opens once for consent. Every upload after that is silent.

If the browser says "Access blocked: <app> has not completed the Google verification
process" (Error 403: access_denied), the app is still in Testing mode and your account is
not on the allow-list. Fix it in 30 seconds:
   https://console.cloud.google.com/auth/audience  ->  Test users  ->  + ADD USERS
   -> the Google account that owns the YouTube channel  ->  Save
(Alternative: click "Publish app" on that page. You then get a softer "unverified app"
warning with an Advanced -> continue link instead of a hard block.)

Notes:
- One upload costs 1600 of the 10,000 free quota units per day -> about 6 uploads/day.
- New/unverified Cloud projects may force videos to private even if you ask for public.
- The account needs a YouTube channel; if it has none you get youtubeSignupRequired.
