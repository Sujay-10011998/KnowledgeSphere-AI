"use client";

import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import { getInitials } from "@/lib/utils";

type UserAvatarProps = {
  avatarUrl?: string | null;
  name: string;
  className?: string;
};

export function UserAvatar({ avatarUrl, name, className = "" }: UserAvatarProps) {
  const [imageUrl, setImageUrl] = useState<string | null>(null);
  const initials = getInitials(name);
  // Long names have many initials: shrink them so they stay inside the circle.
  const initialsScale = initials.length <= 2 ? 1 : initials.length === 3 ? 0.85 : Math.max(0.5, 2.6 / initials.length);

  useEffect(() => {
    if (!avatarUrl) {
      setImageUrl(null);
      return;
    }

    let active = true;
    let objectUrl: string | null = null;
    void api.get<Blob>(avatarUrl, { responseType: "blob" })
      .then(({ data }) => {
        objectUrl = URL.createObjectURL(data);
        if (active) setImageUrl(objectUrl);
        else URL.revokeObjectURL(objectUrl);
      })
      .catch(() => {
        if (active) setImageUrl(null);
      });

    return () => {
      active = false;
      if (objectUrl) URL.revokeObjectURL(objectUrl);
    };
  }, [avatarUrl]);

  return (
    <span role="img" aria-label={name} className={`inline-flex shrink-0 items-center justify-center overflow-hidden rounded-full bg-gradient-to-br from-brand-500 via-violet-500 to-cyan-400 font-semibold text-white ${className}`}>
      {imageUrl ? (
        // eslint-disable-next-line @next/next/no-img-element -- authenticated blob URL; next/image can't optimize it
        <img src={imageUrl} alt="" className="h-full w-full object-cover" />
      ) : (
        <span aria-hidden="true" className="leading-none tracking-tight" style={{ fontSize: `${initialsScale}em` }}>{initials}</span>
      )}
    </span>
  );
}
