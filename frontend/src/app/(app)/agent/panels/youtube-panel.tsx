"use client";

// The YouTube panel's body: the video the agent last started, and nothing else.
// No address bar, no navigation — an embed from youtube-nocookie.com only, by design.

import { useApi } from "@/hooks/use-api";

type NowPlaying = { video_id: string | null; url: string | null };

export function YoutubeBody() {
  const playing = useApi<NowPlaying>("/youtube/current", { pollMs: 5000 });
  const id = playing.data?.video_id;
  if (!id) {
    return (
      <div className="flex flex-1 items-center justify-center p-6 text-center text-sm text-muted-foreground">
        Nothing playing yet. Ask the agent to play a YouTube video and it appears here.
      </div>
    );
  }
  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <div className="aspect-video w-full shrink-0 bg-black">
        <iframe
          allow="autoplay; encrypted-media; picture-in-picture"
          allowFullScreen
          className="size-full"
          src={`https://www.youtube-nocookie.com/embed/${id}?autoplay=1&rel=0`}
          title="YouTube player"
        />
      </div>
      <a
        className="truncate px-3 py-2 text-xs text-muted-foreground hover:text-foreground"
        href={`https://www.youtube.com/watch?v=${id}`}
        rel="noreferrer"
        target="_blank"
      >
        Open on YouTube ↗
      </a>
    </div>
  );
}
