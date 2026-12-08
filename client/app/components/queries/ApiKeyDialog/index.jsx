import { extend, mapValues } from "lodash";
import React, { useMemo, useState, useCallback } from "react";
import PropTypes from "prop-types";
import Modal from "antd/lib/modal";
import Input from "antd/lib/input";
import Alert from "antd/lib/alert";
import Button from "antd/lib/button";
import { wrap as wrapDialog, DialogPropType } from "@/components/DialogWrapper";
import CodeBlock from "@/components/CodeBlock";
import { axios } from "@/services/axios";
import { clientConfig } from "@/services/auth";
import notification from "@/services/notification";
import { useUniqueId } from "@/lib/hooks/useUniqueId";

import "./index.less";
import { policy } from "@/services/policy";

function ApiKeyDialog({ dialog, ...props }) {
  const [query, setQuery] = useState(props.query);
  const [updatingApiKey, setUpdatingApiKey] = useState(false);

  const regenerateQueryApiKey = useCallback(() => {
    setUpdatingApiKey(true);
    axios
      .post(`api/queries/${query.id}/regenerate_api_key`)
      .then((data) => {
        setUpdatingApiKey(false);
        setQuery(extend(query.clone(), { api_key: data.api_key }));
      })
      .catch(() => {
        setUpdatingApiKey(false);
        notification.error("Failed to update API key");
      });
  }, [query]);

  const { csvUrl, jsonUrl } = useMemo(
    () => ({
      csvUrl: `${clientConfig.basePath}api/queries/${query.id}/results.csv?api_key=${query.api_key}`,
      jsonUrl: `${clientConfig.basePath}api/queries/${query.id}/results.json?api_key=${query.api_key}`,
    }),
    [query.id, query.api_key]
  );

  const csvResultsLabelId = useUniqueId("csv-results-label");
  const jsonResultsLabelId = useUniqueId("json-results-label");
  const parameterizedResultsLabelId = useUniqueId("parameterized-results-label");

  // The GET results endpoints only return a cached result whose query text matches the saved query
  // text, which never happens once parameter values are applied. For parameterized queries show how
  // to execute the query with parameter values instead.
  const hasParameters = query.hasParameters();
  const apiKeyForParameterizedQuery = query.is_safe ? query.api_key : "<your user API key>";
  const parameterizedRequestExample = useMemo(() => {
    if (!hasParameters) {
      return null;
    }
    // Parameters without a value have to be filled in by the user
    const parameters = mapValues(query.getParameters().getExecutionValues(), (value) =>
      value === null || value === undefined ? "<value>" : value
    );
    const body = JSON.stringify({ parameters });
    return [
      `curl -X POST "${clientConfig.basePath}api/queries/${query.id}/results?api_key=${apiKeyForParameterizedQuery}"`,
      `  -H "Content-Type: application/json"`,
      `  -d '${body.replace(/'/g, "'\\''")}'`,
    ].join(" \\\n");
  }, [hasParameters, query, apiKeyForParameterizedQuery]);

  return (
    <Modal {...dialog.props} width={600} footer={<Button onClick={() => dialog.close(query)}>Close</Button>}>
      <div className="query-api-key-dialog-wrapper">
        <h5>API Key</h5>
        <div className="m-b-20">
          <Input.Group compact>
            <Input readOnly value={query.api_key} aria-label="Query API Key" />
            {policy.canEdit(query) && (
              <Button disabled={updatingApiKey} loading={updatingApiKey} onClick={regenerateQueryApiKey}>
                Regenerate
              </Button>
            )}
          </Input.Group>
        </div>

        <h5>Example API Calls:</h5>
        {hasParameters ? (
          <div data-test="ParameterizedQueryApiExample">
            {!query.is_safe && (
              <Alert
                className="m-b-10"
                type="warning"
                message="This query contains text parameters, so it can't be executed with the query API key. Use your user API key (from your profile page) instead."
              />
            )}
            <span id={parameterizedResultsLabelId}>
              This query has parameters, so its results have to be requested with a POST request that includes the
              parameter values. If the response contains a <code>job</code> instead of a <code>query_result</code>, poll{" "}
              <code>
                api/queries/{query.id}/jobs/&lt;job id&gt;?api_key={apiKeyForParameterizedQuery}
              </code>{" "}
              until the job has finished, then send the same request again to get the result:
            </span>
            <CodeBlock aria-labelledby={parameterizedResultsLabelId} copyable>
              {parameterizedRequestExample}
            </CodeBlock>
          </div>
        ) : (
          <>
            <div className="m-b-10">
              <span id={csvResultsLabelId}>Results in CSV format:</span>
              <CodeBlock aria-labelledby={csvResultsLabelId} copyable>
                {csvUrl}
              </CodeBlock>
            </div>
            <div>
              <span id={jsonResultsLabelId}>Results in JSON format:</span>
              <CodeBlock aria-labelledby={jsonResultsLabelId} copyable>
                {jsonUrl}
              </CodeBlock>
            </div>
          </>
        )}
      </div>
    </Modal>
  );
}

ApiKeyDialog.propTypes = {
  dialog: DialogPropType.isRequired,
  query: PropTypes.shape({
    id: PropTypes.number.isRequired,
    api_key: PropTypes.string,
    can_edit: PropTypes.bool,
    is_safe: PropTypes.bool,
    hasParameters: PropTypes.func.isRequired,
    getParameters: PropTypes.func.isRequired,
  }).isRequired,
};

export default wrapDialog(ApiKeyDialog);
