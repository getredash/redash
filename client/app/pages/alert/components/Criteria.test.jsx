import React from "react";
import { render, screen } from "@testing-library/react";
import Criteria from "./Criteria";

const columnNames = ["errors"];
const resultValues = [{ errors: 5 }, { errors: 9 }, { errors: 2 }];

function renderCriteria(alertOptions, values = resultValues) {
  const { container } = render(
    <Criteria columnNames={columnNames} resultValues={values} alertOptions={alertOptions} />
  );
  return container.querySelector(".alert-criteria-hint").textContent;
}

describe("Criteria", () => {
  test("shows the top row value for the first selector", () => {
    const hint = renderCriteria({ selector: "first", column: "errors", op: ">", value: "1" });

    expect(hint).toBe("Top row value is 5");
    expect(screen.queryByText("Value column")).not.toBeNull();
  });

  test("shows the number of rows and hides the value column for the count selector", () => {
    const hint = renderCriteria({ selector: "count", column: "errors", op: ">", value: "1" });

    expect(hint).toBe("Row count is 3");
    expect(screen.queryByText("Value column")).toBeNull();
  });

  test("counts an empty result as zero rows", () => {
    const hint = renderCriteria({ selector: "count", column: "errors", op: "==", value: "0" }, []);

    expect(hint).toBe("Row count is 0");
  });
});
