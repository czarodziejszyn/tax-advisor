import type { Metadata } from "next";

import { Calculators } from "@/components/Calculators";

export const metadata: Metadata = { title: "Kalkulatory · Doradca Podatkowy AI" };

export default function CalculatorsPage() {
  return <Calculators />;
}
