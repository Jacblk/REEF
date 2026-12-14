import React from "react";
import ReactDOM from "react-dom/client";
import "./styles/index.css";
import { App } from "./App";

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    {window.location.protocol === "file:" && !window.reef
      ? <p role="alert">Reef could not load its desktop bridge. Please reinstall the application.</p>
      : <App />}
  </React.StrictMode>
);
