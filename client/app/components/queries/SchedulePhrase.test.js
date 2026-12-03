import React from "react";
import { render, screen } from "@testing-library/react";
import SchedulePhrase from "./SchedulePhrase";

function renderPhrase(schedule) {
  const phrase = new SchedulePhrase({ schedule, isNew: false });
  return phrase.content;
}

describe("SchedulePhrase", () => {
  test("Shows a plain interval", () => {
    expect(renderPhrase({ interval: 600 })).toEqual(["Every 10 minutes", "Refreshes every 10 minutes"]);
  });

  test("Describes active hours and days", () => {
    const [short, full] = renderPhrase({
      interval: 600,
      active_start: "09:00",
      active_end: "18:00",
      active_days: ["Monday", "Friday"],
      timezone: "Asia/Seoul",
    });
    expect(short).toBe("Every 10 minutes");
    expect(full).toBe("Refreshes every 10 minutes between 09:00 and 18:00 on Mon, Fri (Asia/Seoul)");
  });

  test("Renders Never for new queries", () => {
    render(<SchedulePhrase schedule={{ interval: 600 }} isNew />);
    expect(screen.getByText("Never")).toBeTruthy();
  });
});
