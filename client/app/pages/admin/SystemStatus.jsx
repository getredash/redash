import { omit } from "lodash";
import React from "react";
import PropTypes from "prop-types";

import routeWithUserSession from "@/components/ApplicationArea/routeWithUserSession";
import Layout from "@/components/admin/Layout";
import * as StatusBlock from "@/components/admin/StatusBlock";

import { axios } from "@/services/axios";
import notification from "@/services/notification";
import recordEvent from "@/services/recordEvent";
import routes from "@/services/routes";

import "./system-status.less";

class SystemStatus extends React.Component {
  static propTypes = {
    onError: PropTypes.func,
  };

  static defaultProps = {
    onError: () => {},
  };

  state = {
    queues: [],
    manager: null,
    databaseMetrics: {},
    searchIndex: null,
    isRebuilding: false,
    status: {},
  };

  _refreshTimer = null;

  componentDidMount() {
    recordEvent("view", "page", "admin/status");
    this.refresh();
  }

  componentWillUnmount() {
    clearTimeout(this._refreshTimer);
  }

  // Refresh more often while there's progress to show.
  scheduleRefresh = () => {
    const { searchIndex } = this.state;
    const isUpdating = searchIndex && searchIndex.indexed < searchIndex.total;
    clearTimeout(this._refreshTimer);
    this._refreshTimer = setTimeout(this.refresh, (isUpdating ? 5 : 60) * 1000);
  };

  rebuildSearchIndex = () => {
    this.setState({ isRebuilding: true });
    axios
      .post("api/admin/search_index/rebuild")
      .then((searchIndex) => this.setState({ searchIndex, isRebuilding: false }, this.scheduleRefresh))
      .catch(() => {
        this.setState({ isRebuilding: false });
        notification.error("Failed starting to rebuild the search index.");
      });
  };

  refresh = () => {
    axios
      .get("/status.json")
      .then((data) => {
        this.setState(
          {
            queues: data.manager.queues,
            manager: {
              startedAt: data.manager.started_at * 1000,
              lastRefreshAt: data.manager.last_refresh_at * 1000,
              outdatedQueriesCount: data.manager.outdated_queries_count,
            },
            databaseMetrics: data.database_metrics.metrics || [],
            searchIndex: data.search_index,
            status: omit(data, ["workers", "manager", "database_metrics", "search_index"]),
          },
          this.scheduleRefresh
        );
      })
      .catch((error) => this.props.onError(error));
    // Also when the request fails.
    this._refreshTimer = setTimeout(this.refresh, 60 * 1000);
  };

  render() {
    return (
      <Layout activeTab="system_status">
        <div className="system-status-page">
          <div className="system-status-page-blocks">
            <div className="system-status-page-block">
              <StatusBlock.General info={this.state.status} />
            </div>
            <div className="system-status-page-block">
              <StatusBlock.Manager info={this.state.manager} />
            </div>
            <div className="system-status-page-block">
              <StatusBlock.Queues info={this.state.queues} />
            </div>
            <div className="system-status-page-block">
              <StatusBlock.DatabaseMetrics info={this.state.databaseMetrics} />
            </div>
            <div className="system-status-page-block">
              <StatusBlock.SearchIndex
                info={this.state.searchIndex}
                isRebuilding={this.state.isRebuilding}
                onRebuild={this.rebuildSearchIndex}
              />
            </div>
          </div>
        </div>
      </Layout>
    );
  }
}

routes.register(
  "Admin.SystemStatus",
  routeWithUserSession({
    path: "/admin/status",
    title: "System Status",
    render: (pageProps) => <SystemStatus {...pageProps} />,
  })
);
