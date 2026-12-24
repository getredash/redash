import React from "react";
import Modal from "antd/lib/modal";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { currentUser } from "@/services/auth";
import DataSource from "@/services/data-source";
import { EditDataSource } from "./EditDataSource";

jest.mock("@/components/SettingsWrapper", () => (id, options, WrappedComponent) => WrappedComponent);
jest.mock("@/components/ApplicationArea/routeWithUserSession", () => (route) => route);
jest.mock("@/components/ApplicationArea/navigateTo", () => jest.fn());

describe("EditDataSource with an unsupported data source", () => {
  const dataSource = { id: 1, name: "Old events", type: "removed_runner", options: {}, unsupported: true };

  beforeEach(() => {
    currentUser.isAdmin = true;
    jest.spyOn(DataSource, "get").mockResolvedValue(dataSource);
    jest.spyOn(DataSource, "types").mockResolvedValue([]);
    jest.spyOn(DataSource, "delete").mockResolvedValue();
  });

  afterEach(() => {
    currentUser.isAdmin = undefined;
    jest.restoreAllMocks();
  });

  test("explains that it is unsupported and has no form", async () => {
    render(<EditDataSource dataSourceId="1" />);

    expect(await screen.findByText("This data source is not supported")).toBeTruthy();
    expect(screen.getByText("Old events")).toBeTruthy();
    expect(screen.queryByText("Save")).toBeNull();
    expect(screen.queryByText("Test Connection")).toBeNull();
  });

  test("is shown to non-admins, who can't load the types or delete it", async () => {
    currentUser.isAdmin = false;
    DataSource.types.mockRejectedValue(new Error("403"));
    render(<EditDataSource dataSourceId="1" />);

    expect(await screen.findByText("This data source is not supported")).toBeTruthy();
    expect(DataSource.types).not.toHaveBeenCalled();
    expect(screen.queryByRole("button", { name: "Delete" })).toBeNull();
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

    DataSource.delete.mockReturnValue(new Promise(() => {}));
    // Confirm right away: the first dialog may still be in the page while it closes.
    jest.spyOn(Modal, "confirm").mockImplementation(({ onOk }) => onOk());
    fireEvent.click(pageButton);
    expect(DataSource.delete).toHaveBeenCalledTimes(2);
  });
});
