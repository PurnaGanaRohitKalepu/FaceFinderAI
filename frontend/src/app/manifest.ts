import type { MetadataRoute } from "next";

export default function manifest(): MetadataRoute.Manifest {
  return {
    name: "FaceFinder AI",
    short_name: "FaceFinder",
    description: "Privacy-first Google Drive wedding & event photo finder powered by AI",
    start_url: "/",
    display: "fullscreen",
    orientation: "portrait",
    background_color: "#09090b",
    theme_color: "#09090b",
  };
}
