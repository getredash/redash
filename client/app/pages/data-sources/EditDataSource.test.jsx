import React from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import DataSource from "@/services/data-source";
import { EditDataSource } from "./EditDataSource";

jest.mock("@/components/SettingsWrapper", () => (id, options, WrappedComponent) => WrappedComponent);
jest.mock("@/components/ApplicationArea/routeWithUserSession", () => (route) => route);
jest.mock("@/components/ApplicationArea/navigateTo", () => jest.fn());

describe("EditDataSource with an unsupported data source", () => {
  const dataSource = { id: 1, name: "Old events", type: "removed_runner", options: {}, unsupported: true };

  beforeEach(() => {
    jest.spyOn(DataSource, "get").mockResolvedValue(dataSource);
    jest.spyOn(DataSource, "types").mockResolvedValue([]);
    jest.spyOn(DataSource, "delete").mockResolvedValue();
  });

  afterEach(() => jest.restoreAllMocks());

  test("explains that it is unsupported and has no form", async () => {
    render(<EditDataSource dataSourceId="1" />);

    expect(await screen.findByText("This data source is not supported")).toBeTruthy();
    expect(screen.getByText("Old events")).toBeTruthy();
    expect(screen.queryByText("Save")).toBeNull();
    expect(screen.queryByText("Test Connection")).toBeNull();
  });

  test("deletes it after a confirmation, and can be used again when that fails", async () => {
    let failDelete;
    DataSource.delete.mockReturnValue(new Promise((resolve, reject) => (failDelete = reject)));
    render(<EditDataSource dataSourceId="1" />);
    const pageButton = await screen.findByRole("button", { name: "Delete" });
    const isLoading = () => pageButton.classList.contains("ant-btn-loading");

    fireEvent.click(pageButton);
    await screen.findByText("Are you sure you want to delete this data source?");
    expect(DataSource.delete).not.toHaveBeenCalled();
    expect(isLoading()).toBe(true);

    const deleteButtons = screen.getAllByRole("button", { name: /Delete/ });
    fireEvent.click(deleteButtons[deleteButtons.length - 1]);
    await waitFor(() => expect(DataSource.delete).toHaveBeenCalledWith(dataSource));
    expect(isLoading()).toBe(true);

    failDelete(new Error("failed"));
    await waitFor(() => expect(isLoading()).toBe(false));
  });
});
