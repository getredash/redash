import React from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import DynamicForm from "../DynamicForm";
import helper from "../dynamicFormHelper";

describe("Saved file options", () => {
  function renderForm(allowClear) {
    const type = {
      configuration_schema: {
        properties: {
          jsonKeyFile: { type: "string", title: "JSON Key File", allowClear },
          impersonatedServiceAccount: { type: "string", title: "Target" },
        },
      },
    };
    const target = { id: 1, name: "BigQuery", options: { jsonKeyFile: "--------" } };
    const fields = helper.getFields(type, target);
    const onSubmit = jest.fn((values) => helper.updateTargetWithValues(target, values));
    render(<DynamicForm fields={fields} onSubmit={onSubmit} />);
    return { onSubmit, target };
  }

  test("removes a saved key and sets the impersonation target in one edit", async () => {
    const { onSubmit, target } = renderForm(true);
    const email = "reader@example.iam.gserviceaccount.com";
    fireEvent.click(screen.getByRole("button", { name: "Remove saved file" }));
    fireEvent.change(screen.getByLabelText("Target"), { target: { value: email } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(onSubmit).toHaveBeenCalledTimes(1));
    expect(JSON.parse(JSON.stringify(target.options))).toEqual({ impersonatedServiceAccount: email });
  });

  test("keeps the stored key when the user saves without removing it", async () => {
    const { onSubmit, target } = renderForm(true);
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(onSubmit).toHaveBeenCalledTimes(1));
    expect(target.options.jsonKeyFile).toBe("--------");
  });

  test("other upload fields do not offer removal by default", () => {
    renderForm();
    expect(screen.queryByRole("button", { name: "Remove saved file" })).toBeNull();
  });
});
