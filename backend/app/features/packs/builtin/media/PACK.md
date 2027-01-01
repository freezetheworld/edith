---
name: media
summary: Look at images and videos, make an image or a video from a description, speak a sentence aloud, or play a YouTube video for the owner.
tools: vision_analyze, image_generate, say, video_analyze, video_generate, video_fetch, play_youtube_video
---
vision_analyze takes a workspace file path or a public https URL and a question; it needs a model that accepts images and says so plainly if yours does not. image_generate needs an image model to be configured (it tells you if not) and saves the picture in the transfers folder; give its path to the owner. say speaks one short sentence aloud on the owner's computer; use it only when they asked for spoken updates. video_analyze watches a video file in the workspace by looking at evenly spaced frames (needs ffmpeg and an image-capable model). video_generate needs a video model to be configured and can take minutes; if it is still rendering you get a job id for video_fetch.
play_youtube_video plays a youtube.com or youtu.be link in the owner's YouTube panel (nothing else plays there); use it only when they asked to watch or hear something.
