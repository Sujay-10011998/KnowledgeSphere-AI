import type { MetadataRoute } from "next";

/** Web app manifest: installable on phones and desktops (served at /manifest.webmanifest). */
export default function manifest(): MetadataRoute.Manifest {
  return {
    id: "/dashboard",
    name: "KnowledgeSphere AI",
    short_name: "KnowledgeSphere",
    description: "Enterprise AI knowledge management: ask, search and manage your organization's documents.",
    start_url: "/dashboard",
    scope: "/",
    display: "standalone",
    orientation: "any",
    background_color: "#07080f",
    theme_color: "#5b3fee",
    categories: ["productivity", "business"],
    icons: [
      { src: "/icons/icon-192.png", sizes: "192x192", type: "image/png", purpose: "any" },
      { src: "/icons/icon-512.png", sizes: "512x512", type: "image/png", purpose: "any" },
      { src: "/icons/maskable-512.png", sizes: "512x512", type: "image/png", purpose: "maskable" },
    ],
    shortcuts: [
      { name: "Ask AI", short_name: "Chat", url: "/chat?new=1", icons: [{ src: "/icons/icon-192.png", sizes: "192x192" }] },
      { name: "Search", url: "/search", icons: [{ src: "/icons/icon-192.png", sizes: "192x192" }] },
      { name: "Upload", url: "/upload", icons: [{ src: "/icons/icon-192.png", sizes: "192x192" }] },
    ],
  };
}
