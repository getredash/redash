import React from "react";
import { render, screen } from "@testing-library/react";
import { Query } from "@/services/query";
import { clientConfig } from "@/services/auth";
import ApiKeyDialog from ".";

const dialog = {
  props: {
    visible: true,
    onOk: () => {},
    onCancel: () => {},
    afterClose: () => {},
  },
  close: () => {},
  dismiss: () => {},
};

function renderDialog(query) {
  render(<ApiKeyDialog.Component dialog={dialog} query={query} />);
}

function parameterizedExample() {
  return document.querySelector('[data-test="ParameterizedQueryApiExample"]');
}

describe("ApiKeyDialog", () => {
  beforeEach(() => {
    // jsdom doesn't implement it; CodeBlock uses it to decide whether to show the copy button.
    document.queryCommandSupported = () => false;
    clientConfig.basePath = "https://redash.example.com/";
  });

  test("shows GET results URLs for queries without parameters", () => {
    renderDialog(new Query({ id: 1, api_key: "abc", query: "select 1", is_safe: true }));

    expect(screen.getByText("https://redash.example.com/api/queries/1/results.csv?api_key=abc")).toBeTruthy();
    expect(screen.getByText("https://redash.example.com/api/queries/1/results.json?api_key=abc")).toBeTruthy();
    expect(parameterizedExample()).toBeNull();
  });

  test("shows a POST example with parameter values for parameterized queries", () => {
    renderDialog(
      new Query({
        id: 2,
        api_key: "abc",
        query: "select {{ n }}",
        is_safe: true,
        options: { parameters: [{ name: "n", title: "n", type: "number", value: 5 }] },
      })
    );

    const example = parameterizedExample();
    expect(example).not.toBeNull();
    expect(example.textContent).toContain(
      'curl -X POST "https://redash.example.com/api/queries/2/results?api_key=abc"'
    );
    expect(example.textContent).toContain(`-d '{"parameters":{"n":5}}'`);
    expect(screen.queryByText(/results\.csv/)).toBeNull();
    expect(example.querySelector(".ant-alert")).toBeNull();
  });

  test("warns that the query API key can't be used for queries with text parameters", () => {
    renderDialog(
      new Query({
        id: 3,
        api_key: "abc",
        query: "select '{{ s }}'",
        is_safe: false,
        options: { parameters: [{ name: "s", title: "s", type: "text", value: "it's" }] },
      })
    );

    const example = parameterizedExample();
    expect(example.querySelector(".ant-alert")).not.toBeNull();
    expect(example.textContent).toContain("api_key=<your user API key>");
    expect(example.textContent).not.toContain("api_key=abc");
    expect(example.textContent).toContain(`-d '{"parameters":{"s":"it'\\''s"}}'`);
  });
});
