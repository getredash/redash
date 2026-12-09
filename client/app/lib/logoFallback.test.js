import { showDefaultLogo } from "./logoFallback";

jest.mock("@/assets/images/redash_icon_small.png", () => "/static/images/redash_icon_small.png");

describe("showDefaultLogo", () => {
  test("replaces a missing logo with the Redash icon", () => {
    const image = document.createElement("img");
    image.src = "/static/images/db-logos/custom_runner.png";
    showDefaultLogo({ currentTarget: image });
    expect(image.getAttribute("src")).toBe("/static/images/redash_icon_small.png");
  });

  test("falls back again when a reused image gets another missing logo", () => {
    const image = document.createElement("img");
    image.src = "/static/images/db-logos/first.png";
    showDefaultLogo({ currentTarget: image });
    image.src = "/static/images/db-logos/second.png";
    showDefaultLogo({ currentTarget: image });
    expect(image.getAttribute("src")).toBe("/static/images/redash_icon_small.png");
  });

  test("does nothing if the Redash icon itself fails", () => {
    const image = { getAttribute: () => "/static/images/redash_icon_small.png", src: "unchanged" };
    showDefaultLogo({ currentTarget: image });
    expect(image.src).toBe("unchanged");
  });
});
