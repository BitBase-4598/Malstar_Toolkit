import React from "react";
import ReactDOM from "react-dom/client";
import App from "./App";
import UnlockGate from "./UnlockGate";
import "./styles.css";

ReactDOM.createRoot(document.getElementById("root")).render(
  <React.StrictMode>
    <UnlockGate>
      <App />
    </UnlockGate>
  </React.StrictMode>
);
