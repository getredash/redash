import React from "react";
import { shallow } from "enzyme";
import DynamicFormField from "./DynamicFormField";
import { NumberField } from "./fields";

describe("DynamicFormField integer inputs", () => {
  test.each(["read_timeout", "write_timeout"])("%s preserves numeric values", (name) => {
    const onChange = jest.fn();
    const field = { name, type: "integer" };
    const wrapper = shallow(<DynamicFormField form={{}} field={field} onChange={onChange} />);
    expect(wrapper.type()).toBe(NumberField);
    wrapper.dive().simulate("change", 30);
    expect(onChange).toHaveBeenCalledWith(30);
  });
});
