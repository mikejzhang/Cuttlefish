import { useQuery } from "@tanstack/react-query";

import { api } from "./api";

/** The signed-in user. Pages under <Layout> can rely on it being loaded. */
export function useMe() {
  return useQuery({ queryKey: ["me"], queryFn: api.me, staleTime: Infinity });
}

export function useIsOwner(): boolean {
  return useMe().data?.role === "owner";
}
