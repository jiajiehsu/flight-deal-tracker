/**
 * Central go-live configuration for monetization and alert delivery.
 * Keep ad networks and affiliate IDs blank until the owner confirms go-live.
 */
window.FLIGHT_SITE_CONFIG = {
  siteName: "台灣機票低價雷達",
  ads: {
    enabled: false,
    provider: "adsense",
    clientId: "",
    slots: {
      "top-leaderboard": "",
      "in-feed-deals": "",
      "dest-top-leaderboard": "",
      "dest-mid-rectangle": "",
      "privacy-top-banner": "",
      "footer-banner": "",
      "terminal-banner": "",
    },
  },
  affiliates: {
    partners: {
      skyscanner: {
        active: false,
        trackingParam: "associateid",
        trackingValue: "",
      },
      tripcom: {
        active: false,
        trackingParam: "Allianceid",
        trackingValue: "",
      },
    },
  },
  alerts: {
    // Empty = local preview mode (validates and stores preferences in localStorage).
    // At go-live, set to your Formspree / Cloudflare Worker / email provider endpoint.
    endpoint: "",
  },
};
