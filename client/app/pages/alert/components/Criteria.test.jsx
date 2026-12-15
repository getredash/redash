import React from "react";
import { fireEvent, render, screen } from "@testing-library/react";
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

  test("switches to the count selector and back to a column selector", () => {
    const onChange = jest.fn();
    const editor = (selector) => (
      <Criteria
        columnNames={columnNames}
        resultValues={resultValues}
        alertOptions={{ selector, column: "errors", op: ">", value: "1" }}
        onChange={onChange}
        editMode
      />
    );
    const choose = (option) => {
      fireEvent.mouseDown(screen.getAllByRole("combobox")[0]);
      fireEvent.click(document.querySelector(`.ant-select-item-option[title="${option}"]`));
    };

    const { container, rerender } = render(editor("first"));
    choose("row count");
    expect(onChange).toHaveBeenLastCalledWith({ selector: "count" });

    rerender(editor("count"));
    expect(container.querySelector(".ant-select-selection-item").textContent).toBe("row count");
    expect(screen.queryByText("Value column")).toBeNull();

    choose("max");
    expect(onChange).toHaveBeenLastCalledWith({ selector: "max" });

    rerender(editor("max"));
    expect(screen.queryByText("Value column")).not.toBeNull();
  });

  test("names the row count selector the same way outside edit mode", () => {
    renderCriteria({ selector: "count", column: "errors", op: ">", value: "1" });

    expect(screen.queryByText("row count")).not.toBeNull();
  });

  test.each([">", "==", "!="])("warns about a non-numeric row count threshold for %s", (op) => {
    renderCriteria({ selector: "count", column: "errors", op, value: "many" });

    expect(screen.queryByText("Threshold must be a number.")).not.toBeNull();
  });

  test("still accepts a text threshold for a column value with ==", () => {
    const { container } = render(
      <Criteria
        columnNames={columnNames}
        resultValues={[{ errors: "none" }]}
        alertOptions={{ selector: "first", column: "errors", op: "==", value: "none" }}
      />
    );

    expect(container.querySelector(".warning-icon-danger")).toBeNull();
  });
});
