import React from "react";
import { createRoot } from "react-dom/client";
import App from "./App";
import Workspace from "./Workspace";
createRoot(document.getElementById("root")!).render(
  new URLSearchParams(window.location.search).get("advanced") === "1" ? <App /> : <Workspace />,
);
