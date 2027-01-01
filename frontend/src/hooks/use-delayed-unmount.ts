"use client";

import { useEffect, useState } from "react";

/** True while `open`, and for `delay` ms after it closes, so a closing panel can finish sliding out before it unmounts. */
export function useDelayedUnmount(open: boolean, delay: number) {
  const [lingering, setLingering] = useState(false);
  useEffect(() => {
    const timer = setTimeout(() => setLingering(open), open ? 0 : delay);
    return () => clearTimeout(timer);
  }, [open, delay]);
  return open || lingering;
}
