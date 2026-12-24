import React from "react";
import ReactDOM from "react-dom/client";
import LclDashboard from "./LclDashboard";
import UnlockGate from "./UnlockGate";
import "./styles.css";

ReactDOM.createRoot(document.getElementById("root")).render(
  <React.StrictMode>
    <UnlockGate>
      <LclDashboard />
    </UnlockGate>
  </React.StrictMode>
);
