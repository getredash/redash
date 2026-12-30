import React from "react";
import { render } from "@testing-library/react";
import L from "leaflet";
import Renderer from "./Renderer";
import getOptions from "./getOptions";

jest.mock("leaflet/dist/images/marker-icon.png", () => "marker-icon.png");
jest.mock("leaflet/dist/images/marker-icon-2x.png", () => "marker-icon-2x.png");
jest.mock("leaflet/dist/images/marker-shadow.png", () => "marker-shadow.png");

describe("Visualizations -> Map -> Renderer", () => {
  const columns = [
    { name: "lat", type: "float" },
    { name: "lon", type: "float" },
  ];
  const rows = [{ lat: 35, lon: 139 }];
  const options = getOptions({ clusterMarkers: false } as any);

  afterEach(() => {
    jest.restoreAllMocks();
  });

  test("fits markers when query results arrive after the map mounts", () => {
    const fitBounds = jest.spyOn(L.Map.prototype, "fitBounds");
    const { rerender } = render(<Renderer data={{ columns, rows: [] }} options={options} />);

    rerender(<Renderer data={{ columns, rows }} options={options} />);

    expect(fitBounds).toHaveBeenCalledWith(L.latLngBounds([[35, 139]]), expect.anything());
  });

  test("keeps saved bounds when query results change", () => {
    const fitBounds = jest.spyOn(L.Map.prototype, "fitBounds");
    const savedOptions = { ...options, bounds: L.latLngBounds([30, 130], [40, 140]) };
    const { rerender } = render(<Renderer data={{ columns, rows: [] }} options={savedOptions} />);
    expect(fitBounds).toHaveBeenCalledWith(savedOptions.bounds, expect.anything());

    rerender(<Renderer data={{ columns, rows }} options={savedOptions} />);

    expect(fitBounds).toHaveBeenCalledTimes(1);
  });
});
