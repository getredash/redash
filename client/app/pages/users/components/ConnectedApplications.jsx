import React, { useCallback, useEffect, useState } from "react";
import Button from "antd/lib/button";
import Modal from "antd/lib/modal";
import OAuth from "@/services/oauth";
import notification from "@/services/notification";
import { formatDate } from "@/lib/utils";

export default function ConnectedApplications() {
  const [applications, setApplications] = useState(null);
  const [hasError, setHasError] = useState(false);

  const load = useCallback(
    () =>
      OAuth.getConnections()
        .then((data) => {
          setApplications(data);
          setHasError(false);
        })
        .catch(() => setHasError(true)),
    []
  );

  useEffect(() => {
    load();
  }, [load]);

  const revoke = (application) => {
    Modal.confirm({
      title: "Revoke Access",
      content: `${application.name} will no longer be able to access Redash as you.`,
      okText: "Revoke",
      okType: "danger",
      onOk: () =>
        OAuth.revokeConnection(application)
          .then(load)
          .catch(() => {
            notification.error("Failed revoking access.");
          }),
      maskClosable: true,
      autoFocusButton: null,
    });
  };

  return (
    <div data-test="ConnectedApplications">
      <hr />
      <h5>Connected Applications</h5>
      {hasError && <p>Failed loading applications.</p>}
      {!hasError && applications && applications.length === 0 && (
        <p className="text-muted">No applications have access to your account.</p>
      )}
      {!hasError &&
        applications &&
        applications.map((application) => (
          <div key={application.id} className="d-flex align-items-center m-b-10">
            <div className="flex-fill p-r-10" style={{ minWidth: 0, overflowWrap: "anywhere" }}>
              <strong>{application.name}</strong>
              {application.is_disabled && <span className="text-muted"> (disabled by an admin)</span>}
              {application.is_self_described && <div>{new URL(application.client_id).host}</div>}
              <div className="text-muted">
                {application.scopes.join(", ")} &middot; connected {formatDate(application.connected_at)}
              </div>
            </div>
            <Button aria-label={`Revoke access of ${application.name}`} onClick={() => revoke(application)}>
              Revoke
            </Button>
          </div>
        ))}
    </div>
  );
}
