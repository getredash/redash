import prepareData from "./prepareData";

function cleanSeries(series: any) {
  return series.map(({ sourceData, sourceItems, ...rest }: any) => rest);
}

describe("Visualizations", () => {
  describe("Chart", () => {
    describe("prepareData", () => {
      describe("heatmap", () => {
        test("default", () => {
          const { input, output } = require("./fixtures/prepareData/heatmap/default");
          const series = prepareData(input.data, input.options);
          expect(series).toEqual(output.series);
        });
        test("sorted", () => {
          const { input, output } = require("./fixtures/prepareData/heatmap/sorted");
          const series = prepareData(input.data, input.options);
          expect(series).toEqual(output.series);
        });
        test("reversed", () => {
          const { input, output } = require("./fixtures/prepareData/heatmap/reversed");
          const series = prepareData(input.data, input.options);
          expect(series).toEqual(output.series);
        });
        test("sorted & reversed", () => {
          const { input, output } = require("./fixtures/prepareData/heatmap/sorted");
          const series = prepareData(input.data, input.options);
          expect(series).toEqual(output.series);
        });
        test("with labels", () => {
          const { input, output } = require("./fixtures/prepareData/heatmap/with-labels");
          const series = prepareData(input.data, input.options);
          expect(series).toEqual(output.series);
        });
      });

      describe("pie", () => {
        test("default", () => {
          const { input, output } = require("./fixtures/prepareData/pie/default");
          const series = cleanSeries(prepareData(input.data, input.options));
          expect(series).toEqual(output.series);
        });

        test("without X mapped", () => {
          const { input, output } = require("./fixtures/prepareData/pie/without-x");
          const series = cleanSeries(prepareData(input.data, input.options));
          expect(series).toEqual(output.series);
        });

        test("without labels", () => {
          const { input, output } = require("./fixtures/prepareData/pie/without-labels");
          const series = cleanSeries(prepareData(input.data, input.options));
          expect(series).toEqual(output.series);
        });

        test("custom tooltip", () => {
          const { input, output } = require("./fixtures/prepareData/pie/custom-tooltip");
          const series = cleanSeries(prepareData(input.data, input.options));
          expect(series).toEqual(output.series);
        });
      });

      describe("bar (column)", () => {
        test("default", () => {
          const { input, output } = require("./fixtures/prepareData/bar/default");
          const series = cleanSeries(prepareData(input.data, input.options));
          expect(series).toEqual(output.series);
        });

        test("stacked", () => {
          const { input, output } = require("./fixtures/prepareData/bar/stacked");
          const series = cleanSeries(prepareData(input.data, input.options));
          expect(series).toEqual(output.series);
        });

        test("normalized values", () => {
          const { input, output } = require("./fixtures/prepareData/bar/normalized");
          const series = cleanSeries(prepareData(input.data, input.options));
          expect(series).toEqual(output.series);
        });
      });

      describe("lines & area", () => {
        test("default", () => {
          const { input, output } = require("./fixtures/prepareData/line-area/default");
          const series = cleanSeries(prepareData(input.data, input.options));
          expect(series).toEqual(output.series);
        });

        test("stacked", () => {
          const { input, output } = require("./fixtures/prepareData/line-area/stacked");
          const series = cleanSeries(prepareData(input.data, input.options));
          expect(series).toEqual(output.series);
        });

        test("normalized values", () => {
          const { input, output } = require("./fixtures/prepareData/line-area/normalized");
          const series = cleanSeries(prepareData(input.data, input.options));
          expect(series).toEqual(output.series);
        });

        test("stacked & normalized values", () => {
          const { input, output } = require("./fixtures/prepareData/line-area/normalized-stacked");
          const series = cleanSeries(prepareData(input.data, input.options));
          expect(series).toEqual(output.series);
        });

        test("keep missing values", () => {
          const { input, output } = require("./fixtures/prepareData/line-area/keep-missing-values");
          const series = cleanSeries(prepareData(input.data, input.options));
          expect(series).toEqual(output.series);
        });

        test("convert missing values to 0", () => {
          const { input, output } = require("./fixtures/prepareData/line-area/missing-values-0");
          const series = cleanSeries(prepareData(input.data, input.options));
          expect(series).toEqual(output.series);
        });
      });

      describe("scatter", () => {
        test("default", () => {
          const { input, output } = require("./fixtures/prepareData/scatter/default");
          const series = cleanSeries(prepareData(input.data, input.options));
          expect(series).toEqual(output.series);
        });

        test("without labels", () => {
          const { input, output } = require("./fixtures/prepareData/scatter/without-labels");
          const series = cleanSeries(prepareData(input.data, input.options));
          expect(series).toEqual(output.series);
        });

        test("uses unified x lookup when sortX unifies category scatter series", () => {
          const options = {
            globalSeriesType: "scatter",
            numberFormat: "0,0[.]00000",
            percentFormat: "0[.]00%",
            textFormat: "{{ Name }}",
            showDataLabels: true,
            sortX: true,
            direction: { type: "counterclockwise" },
            xAxis: { type: "category", labels: { enabled: true } },
            yAxis: [{ type: "linear" }, { type: "linear", opposite: true }],
            series: { stacking: null, error_y: { type: "data", visible: true } },
            seriesOptions: {
              a: { type: "scatter", color: "red" },
              b: { type: "scatter", color: "blue" },
            },
            columnMapping: { x: "x", y1: "y" },
            missingValuesAsZero: true,
          };
          const data = [
            {
              name: "a",
              data: [{ x: "z", y: 10, $raw: { Name: "Zoe" } }],
            },
            {
              name: "b",
              data: [{ x: "a", y: 20, $raw: { Name: "Alice" } }],
            },
          ];

          const [seriesA, seriesB] = prepareData(data, options);
          expect(seriesA.x).toEqual(["a", "z"]);
          expect(seriesA.text).toEqual(["{{ Name }}", "Zoe"]);
          expect(seriesB.x).toEqual(["a", "z"]);
          expect(seriesB.text).toEqual(["Alice", "{{ Name }}"]);
        });
      });

      describe("bubble", () => {
        test("default", () => {
          const { input, output } = require("./fixtures/prepareData/bubble/default");
          const series = cleanSeries(prepareData(input.data, input.options));
          expect(series).toEqual(output.series);
        });
      });

      describe("box", () => {
        test("default", () => {
          const { input, output } = require("./fixtures/prepareData/box/default");
          const series = cleanSeries(prepareData(input.data, input.options));
          expect(series).toEqual(output.series);
        });

        test("with points", () => {
          const { input, output } = require("./fixtures/prepareData/box/with-points");
          const series = cleanSeries(prepareData(input.data, input.options));
          expect(series).toEqual(output.series);
        });

        test("keeps per-row data labels when rows share the same x value", () => {
          const options = {
            globalSeriesType: "box",
            numberFormat: "0,0[.]00000",
            percentFormat: "0[.]00%",
            textFormat: "{{ Name }}",
            showDataLabels: true,
            direction: { type: "counterclockwise" },
            xAxis: { type: "-", labels: { enabled: true } },
            yAxis: [{ type: "linear" }, { type: "linear", opposite: true }],
            series: { stacking: null, error_y: { type: "data", visible: true } },
            seriesOptions: {
              a: { type: "box", color: "red" },
            },
            columnMapping: { x: "x", y1: "y" },
            missingValuesAsZero: true,
          };
          const data = [
            {
              name: "a",
              data: [
                { x: "group", y: 10, $raw: { Name: "Alice" } },
                { x: "group", y: 20, $raw: { Name: "Bob" } },
                { x: "group", y: 100, $raw: { Name: "Carol" } },
                { x: "group", y: 15, $raw: { Name: "Erik" } },
              ],
            },
          ];

          const [series] = prepareData(data, options);
          expect(series.text).toEqual(["Alice", "Bob", "Carol", "Erik"]);
        });

        test("keeps per-row data labels aligned with sorted categories", () => {
          const options = {
            globalSeriesType: "box",
            numberFormat: "0,0[.]00000",
            percentFormat: "0[.]00%",
            textFormat: "{{ Name }}",
            showDataLabels: true,
            sortX: true,
            direction: { type: "counterclockwise" },
            xAxis: { type: "category", labels: { enabled: true } },
            yAxis: [{ type: "linear" }, { type: "linear", opposite: true }],
            series: { stacking: null, error_y: { type: "data", visible: true } },
            seriesOptions: {
              a: { type: "box", color: "red" },
            },
            columnMapping: { x: "x", y1: "y" },
            missingValuesAsZero: true,
          };
          const data = [
            {
              name: "a",
              data: [
                { x: "b", y: 10, $raw: { Name: "Bob" } },
                { x: "a", y: 1, $raw: { Name: "Alice" } },
                { x: "b", y: 200, $raw: { Name: "Erik" } },
              ],
            },
          ];

          const [series] = prepareData(data, options);
          expect(series.x).toEqual(["a", "b", "b"]);
          expect(series.text).toEqual(["Alice", "Bob", "Erik"]);
        });
      });
    });
  });
});
