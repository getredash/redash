import { map } from "lodash";
import React from "react";
import Button from "antd/lib/button";
import Modal from "antd/lib/modal";

import routeWithUserSession from "@/components/ApplicationArea/routeWithUserSession";
import Paginator from "@/components/Paginator";
import wrapSettingsTab from "@/components/SettingsWrapper";
import { wrap as itemsList, ControllerType } from "@/components/items-list/ItemsList";
import { ItemsSource } from "@/components/items-list/classes/ItemsSource";
import { StateStorage } from "@/components/items-list/classes/StateStorage";
import LoadingState from "@/components/items-list/components/LoadingState";
import ItemsTable, { Columns } from "@/components/items-list/components/ItemsTable";

import { clientConfig, currentUser } from "@/services/auth";
import notification from "@/services/notification";
import OAuth from "@/services/oauth";
import routes from "@/services/routes";

class OAuthClientsList extends React.Component {
  static propTypes = {
    controller: ControllerType.isRequired,
  };

  listColumns = [
    Columns.custom.sortable(
      (text, client) => (
        <div style={{ overflowWrap: "anywhere" }}>
          <strong>{client.name}</strong>
          <div className="text-muted">{client.client_id}</div>
        </div>
      ),
      { title: "Name", field: "name" }
    ),
    Columns.custom((text, client) => (client.is_self_described ? "No" : "Yes"), {
      title: "Registered",
      field: "is_self_described",
      width: "1%",
      className: "text-nowrap",
    }),
    Columns.custom(
      (redirectUris) => (
        <div style={{ overflowWrap: "anywhere" }}>
          {map(redirectUris, (uri) => (
            <div key={uri}>{uri}</div>
          ))}
        </div>
      ),
      { title: "Sends Users To", field: "redirect_uris" }
    ),
    Columns.custom.sortable((text) => text, {
      title: "Users",
      field: "users_count",
      width: "1%",
      className: "text-nowrap",
    }),
    Columns.date.sortable({ title: "Added At", field: "created_at", width: "1%", className: "text-nowrap" }),
    Columns.custom(
      (text, client) =>
        client.is_disabled ? (
          <Button className="w-100" onClick={() => this.enable(client)}>
            Enable
          </Button>
        ) : (
          <Button type="danger" className="w-100" onClick={() => this.disable(client)}>
            Disable
          </Button>
        ),
      { width: "1%" }
    ),
  ];

  enable = (client) =>
    OAuth.enableClient(client)
      .then(() => this.props.controller.update())
      .catch(() => {
        notification.error("Failed enabling application.");
      });

  disable = (client) => {
    Modal.confirm({
      title: "Disable Application",
      content: `${client.name} will lose access to Redash, and users won't be able to connect it again.`,
      okText: "Disable",
      okType: "danger",
      onOk: () =>
        OAuth.disableClient(client)
          .then(() => this.props.controller.update())
          .catch(() => {
            notification.error("Failed disabling application.");
          }),
      maskClosable: true,
      autoFocusButton: null,
    });
  };

  render() {
    const { controller } = this.props;

    return (
      <div data-test="OAuthClientsList">
        <p>Applications that can access Redash once a user approves them.</p>
        {!controller.isLoaded && <LoadingState className="" />}
        {controller.isLoaded && controller.isEmpty && <div className="text-center">There are no applications yet.</div>}
        {controller.isLoaded && !controller.isEmpty && (
          <div className="table-responsive">
            <ItemsTable
              items={controller.pageItems}
              columns={this.listColumns}
              orderByField={controller.orderByField}
              orderByReverse={controller.orderByReverse}
              toggleSorting={controller.toggleSorting}
            />
            <Paginator
              showPageSizeSelect
              totalCount={controller.totalItemsCount}
              pageSize={controller.itemsPerPage}
              onPageSizeChange={(itemsPerPage) => controller.updatePagination({ itemsPerPage })}
              page={controller.page}
              onChange={(page) => controller.updatePagination({ page })}
            />
          </div>
        )}
      </div>
    );
  }
}

const OAuthClientsListPage = wrapSettingsTab(
  "OAuthClients.List",
  {
    title: "Applications",
    path: "applications",
    order: 8,
    isAvailable: () => currentUser.isAdmin && clientConfig.oauthServerEnabled,
  },
  itemsList(
    OAuthClientsList,
    () =>
      new ItemsSource({
        isPlainList: true,
        doRequest: () => OAuth.getClients(),
      }),
    () => new StateStorage({ orderByField: "name", itemsPerPage: 20 })
  )
);

routes.register(
  "OAuthClients.List",
  routeWithUserSession({
    path: "/applications",
    title: "Applications",
    render: (pageProps) => <OAuthClientsListPage {...pageProps} currentPage="applications" />,
  })
);
