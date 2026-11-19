Watermark images
================

Drop a PNG here and set its file NAME in config.json:

    "watermark": { "enabled": true, "image": "logo.png" }

Use a transparent background. The image is scaled to `watermark.size` pixels
tall and drawn under the captions, so it never covers the hook, the captions
or the credit line.

Text watermarks need no file: set `watermark.text` instead.
