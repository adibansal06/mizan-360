import { useEffect, useRef } from "react";
import { useLocation } from "react-router";

/** The vendor's card, and two places on it, that other cards lead to. */
export const VENDOR_ID = "vendor";
export const ADDRESS_ID = "vendor-address";
export const CONFIRM_ID = "confirm-vendor";

/** Another page sent the person to this place: the cursor goes there as soon as it exists. */
export function useArrival<Element extends HTMLElement>(id: string) {
  const { hash } = useLocation();
  const place = useRef<Element>(null);
  useEffect(() => {
    if (hash === `#${id}`) place.current?.focus();
  }, [hash, id]);
  return place;
}
