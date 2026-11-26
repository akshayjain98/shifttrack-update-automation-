"use client";

import { useParams } from "next/navigation";

import { UpdateEditor } from "@/components/updates/UpdateEditor";

export default function UpdatePage() {
  const { id } = useParams<{ id: string }>();
  return <UpdateEditor id={id === "new" ? null : id} />;
}
