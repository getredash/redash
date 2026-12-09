import { showDefaultLogo } from "./logoFallback";

jest.mock("@/assets/images/redash_icon_small.png", () => "/static/images/redash_icon_small.png");

describe("showDefaultLogo", () => {
  test("replaces a missing logo with the Redash icon", () => {
    const image = document.createElement("img");
    image.src = "/static/images/db-logos/custom_runner.png";
    showDefaultLogo({ currentTarget: image });
    expect(image.getAttribute("src")).toBe("/static/images/redash_icon_small.png");
  });

  test("does not retry if the Redash icon fails too", () => {
    const image = document.createElement("img");
    showDefaultLogo({ currentTarget: image });
    image.src = "/still-broken.png";
    showDefaultLogo({ currentTarget: image });
    expect(image.getAttribute("src")).toBe("/still-broken.png");
  });
});
