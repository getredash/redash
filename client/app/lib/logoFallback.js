import defaultLogoUrl from "@/assets/images/redash_icon_small.png";

// Query runners and destinations added outside this repository usually have no
// logo, which renders as a broken image. Show the Redash icon instead.
export function showDefaultLogo(event) {
  const image = event.currentTarget;
  // Stop only when the Redash icon itself failed, so it cannot loop. A flag on
  // the element would not work: React reuses image elements across list items.
  if (image.getAttribute("src") === defaultLogoUrl) {
    return;
  }
  image.src = defaultLogoUrl;
}
