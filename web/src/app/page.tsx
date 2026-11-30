"use client";

import { useRouter } from "next/navigation";
import { useEffect } from "react";
import { useMe } from "@/lib/api/hooks";
import { Landing } from "./_landing/landing";

/**
 * Entry (ADR-0045, replacing the redirect-only entry of ADR-0021): visitors see the landing
 * page; a signed-in account goes on to the app, or to verify first if it hasn't. The landing
 * renders while the session check runs, so visitors never wait on a spinner.
 */
export default function Home() {
  const router = useRouter();
  const me = useMe();

  useEffect(() => {
    if (me.data && !me.data.email_verified) router.replace("/verify");
    else if (me.data) router.replace("/home");
  }, [me.data, router]);

  return <Landing />;
}
