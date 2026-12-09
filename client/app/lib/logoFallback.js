import defaultLogoUrl from "@/assets/images/redash_icon_small.png";

// Query runners and destinations added outside this repository usually have no
// logo, which renders as a broken image. Show the Redash icon instead.
export function showDefaultLogo(event) {
  const image = event.currentTarget;
  if (image.dataset.defaultLogo) {
    return;
  }
  image.dataset.defaultLogo = "true";
  image.src = defaultLogoUrl;
}
