import { axios } from "@/services/axios";

const OAuth = {
  getConnections: () => axios.get("api/oauth/connections"),
  revokeConnection: ({ id }) => axios.delete(`api/oauth/connections/${id}`),
  getClients: () => axios.get("api/oauth/clients"),
  disableClient: ({ id }) => axios.post(`api/oauth/clients/${id}/disable`),
  enableClient: ({ id }) => axios.delete(`api/oauth/clients/${id}/disable`),
};

export default OAuth;
