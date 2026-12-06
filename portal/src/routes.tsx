import type { RouteObject } from "react-router";

import { Layout } from "./components/Layout";
import { IntakeForm } from "./pages/IntakeForm";
import { NotFound } from "./pages/NotFound";
import { TicketList } from "./pages/TicketList";
import { TicketPage } from "./pages/TicketPage";

export const routes: RouteObject[] = [
  {
    element: <Layout />,
    children: [
      { index: true, element: <TicketList /> },
      { path: "new", element: <IntakeForm /> },
      { path: "tickets/:id", element: <TicketPage /> },
      { path: "*", element: <NotFound /> },
    ],
  },
];
