# Shorts Studio

Free tool for Windows that turns long YouTube videos into captioned vertical Shorts and uploads them
to your channel as **private**, so you check each one before anyone sees it. Paste a link, or let
Autopilot watch channels for new videos and live streams.

![Shorts Studio: paste a link and make clips](docs/screenshots/home.jpg)

- Finds the best moments, cuts them to 20-60 seconds and makes them 1080x1920
- Adds captions you can read, a hook at the start and a credit line
- Uploads to YouTube as private, with a title, description and hashtags
- **Heat graph:** see where a long video or stream gets exciting, tick the moments and make them all at once
- **Clip editor:** trim, change the layout, captions and hook, add stickers and sounds
- **Cover maker:** 10 headline styles for your Short's cover
- **Before you post:** checks length, title, hashtags, credit, permission and music before a clip goes public
- **Free up space:** delete old videos and clips you no longer need
- Optional: vidIQ titles and tags that people search for
- Everything happens in one simple dashboard, with a personal phone app too

Only clip videos you own or have permission to use.

## Screenshots

<table>
  <tr>
    <td width="50%"><img src="docs/screenshots/clips.jpg" alt="Your clips"><br><b>Your clips:</b> every Short, and who can see it</td>
    <td width="50%"><img src="docs/screenshots/moments.jpg" alt="Heat graph"><br><b>Heat graph:</b> the best moments of a long video</td>
  </tr>
  <tr>
    <td><img src="docs/screenshots/editor.jpg" alt="Clip editor"><br><b>Clip editor:</b> looks, trim, captions, stickers and sounds</td>
    <td><img src="docs/screenshots/cover.jpg" alt="Cover maker"><br><b>Cover maker:</b> a headline cover in one tap</td>
  </tr>
  <tr>
    <td><img src="docs/screenshots/check.jpg" alt="Before you post"><br><b>Before you post:</b> what to look at before going public</td>
    <td><img src="docs/screenshots/auto.jpg" alt="Autopilot"><br><b>Autopilot:</b> new videos from your channels, clipped for you</td>
  </tr>
</table>

<p align="center"><img src="docs/screenshots/phone.jpg" alt="Phone app" width="520"><br><b>On your phone</b></p>

<sub>The screenshots use made-up example clips.</sub>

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
