import React from "react";
import moment from "moment";
import { fireEvent, render, screen } from "@testing-library/react";
import NotificationTemplate from "./NotificationTemplate";

function previewValue(selector, values, column = "load") {
  render(
    <NotificationTemplate
      alert={{ id: 1, name: "Load", options: { selector, column, op: ">", value: "80" } }}
      query={{ id: 1, name: "Servers" }}
      columnNames={["load"]}
      resultValues={values.map((load) => ({ load }))}
      subject="{{QUERY_RESULT_VALUE}}"
      setSubject={() => {}}
      setBody={() => {}}
    />
  );
  fireEvent.click(screen.getByRole("switch"));
  return screen.getByLabelText("Subject").value;
}

describe("NotificationTemplate preview", () => {
  test.each([
    ["max", [10, 95, 40], "95"],
    ["min", [95, 10], "10"],
    ["first", [10, 95, 40], "10"],
    ["max", ["9", "10"], "10"],
    ["max", ["NaN", 7, 3], "7"],
    ["max", ["NaN"], "UNKNOWN"],
    ["max", [], "UNKNOWN"],
    ["max", [-5, null], "UNKNOWN"],
    ["min", [10, "n/a"], "UNKNOWN"],
    ["max", [moment("2026-01-01")], "UNKNOWN"],
  ])("%s of %j is %s", (selector, values, expected) => {
    expect(previewValue(selector, values)).toBe(expected);
  });

  test("shows UNKNOWN when the column is not in the result", () => {
    expect(previewValue("max", [10, 95], "missing")).toBe("UNKNOWN");
  });
});
