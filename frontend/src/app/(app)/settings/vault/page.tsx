"use client";

// The Vault moved out of Settings to its own page (docs/52). Old links (/settings/vault#notes/x.md) land on the file.

import { useRouter } from "next/navigation";
import { useEffect } from "react";

export default function Page() {
  const router = useRouter();
  useEffect(() => {
    router.replace(`/vault${window.location.hash}`);
  }, [router]);
  return null;
}
