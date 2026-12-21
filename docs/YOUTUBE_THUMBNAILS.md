# Thumbnails for long videos

Rules for every long YouTube video, taken from three public thumbnail guides (youtube-agent-skill, claude-youtube,
thumbnail-engine) and the first video's failed one, which was a dark slide full of small text.

1. **At most 3 words on the picture**, and never the title again: the title says the topic, the picture shows the tension.
2. **One big face with a strong emotion** (a TestDay character, never a real person), about 40–45% of the width, eyes
   towards the viewer or the text.
3. **At most three things**: the face, the words, one object (an answer option, a timer, a score).
4. **Two or three colours, strong contrast.** A bright plain background; YouTube's page is white or almost black, so avoid both.
5. **Read it at 246 x 138 px**, the size on a phone. If the words or the emotion are not clear at once, start again.
6. Keep the bottom right corner free: YouTube puts the video length there.
7. 1280 x 720, PNG or JPEG, under 2 MB.
8. Make three different ideas, compare them side by side at phone size, and choose one. No false promise: the picture must
   show something that is in the video.

Example: the first video: a chosen FALSE, a red cross, "XATO!", a shocked Aziz.

To replace the thumbnail of a video that is already on YouTube, send the picture to
`POST /api/admin/youtube/long/part?file=<id>&n=0`, then `POST /api/admin/youtube/long {"video": "<YouTube id>", "thumbnail": "<id>"}`.
