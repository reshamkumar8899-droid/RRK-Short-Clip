# Shorts Studio

Free tool for Windows that turns long YouTube videos into captioned vertical Shorts and uploads them
to your channel as **private**, so you check each one before anyone sees it. Paste a link, or let
Autopilot watch channels for new videos and live streams.

- Finds the best moments, cuts them to 20-60 seconds and makes them 1080x1920
- Adds captions you can read, a hook at the start and a credit line
- Uploads to YouTube as private, with a title, description and hashtags
- Optional: vidIQ titles and tags that people search for
- Everything happens in one simple dashboard

Only clip videos you own or have permission to use.

## Install (one command)

Open **PowerShell** (press the Windows key, type `powershell`, press Enter), paste this and press Enter:

```powershell
irm https://raw.githubusercontent.com/reshamkumar8899-droid/RRK-Short-Clip/master/install.ps1 | iex
```

It installs everything it needs (Python and FFmpeg, both free), puts **Shorts Studio** on your desktop
and opens the dashboard. The first start takes a few minutes. Run the same command again to update;
your clips and settings are kept.

No PowerShell? Click **Code → Download ZIP** above, right-click the ZIP, choose **Extract All**, and
double-click **Start Shorts Studio** in the new folder.

## Use it

1. **Settings → Connect YouTube.** The first time, the page shows four short steps to get a free
   Google file. You do this only once.
2. **Settings → AI titles** (optional, free): paste a Google AI key for better titles and hooks.
3. **Create:** paste a video link and click **Make clips**.
4. **Clips:** watch each clip, change the title if you like, and make it public.

**Autopilot:** add channels on the Autopilot page. Every few hours it clips their new videos and
finished live streams, and uploads the clips as private. It runs even when the dashboard is closed,
as long as the PC is on.

To open the dashboard later, double-click **Shorts Studio** on your desktop. Shorts Studio runs while
its black window is open; close that window to stop it.

## Good to know

| Question | Answer |
|---|---|
| Does it cost money? | No. The Google AI key is free. vidIQ is optional and uses your own vidIQ credits. |
| Will it post without asking me? | No. Every upload is private until you make it public. |
| How many uploads a day? | 6 by default, to stay inside YouTube's free daily limit. |
| The YouTube sign-in stopped working | In Google Cloud, open Audience and click **Publish app**, then click **Connect again** in Settings. Apps left in Testing are signed out after 7 days. |
| Mac or Linux? | Not with the one-click setup yet. The command line works; see the technical guide. |

The command line, the editor at `/studio`, the phone app and every setting are explained in the
[technical guide](docs/ADVANCED.md).
