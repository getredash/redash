import React from "react";
import Button from "antd/lib/button";
import Upload from "antd/lib/upload";
import UploadOutlinedIcon from "@ant-design/icons/UploadOutlined";

export default function FileField({ form, field, ...otherProps }) {
  const { name, initialValue, allowClear } = field;
  const { getFieldValue } = form;
  const value = getFieldValue(name);
  const disabled = value !== undefined && value !== initialValue;

  return (
    <>
      <Upload {...otherProps} beforeUpload={() => false}>
        <Button disabled={disabled}>
          <UploadOutlinedIcon /> Click to upload
        </Button>
      </Upload>
      {allowClear && initialValue && value === initialValue && (
        <Button htmlType="button" type="link" onClick={() => otherProps.onChange({ fileList: [] })}>
          Remove saved file
        </Button>
      )}
    </>
  );
}
