import { useEffect, useState } from "react";

/**
 * Track browser connectivity via navigator.onLine plus the window
 * online/offline events (PLAN.md §4 requires a recognizable offline
 * state; fetch failures alone only surface as generic errors).
 */
export function useOnlineStatus(): boolean {
  const [online, setOnline] = useState(() => navigator.onLine);

  useEffect(() => {
    const onOnline = () => setOnline(true);
    const onOffline = () => setOnline(false);
    window.addEventListener("online", onOnline);
    window.addEventListener("offline", onOffline);
    return () => {
      window.removeEventListener("online", onOnline);
      window.removeEventListener("offline", onOffline);
    };
  }, []);

  return online;
}
