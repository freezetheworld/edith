import type { Metadata } from "next";
import { Suspense } from "react";
import { SelfEditPage } from "./selfedit-client";

export const metadata: Metadata = { title: "Self-edit" };

export default function Page() {
  return (
    <Suspense>
      <SelfEditPage />
    </Suspense>
  ); // useSearchParams needs a Suspense boundary
}
