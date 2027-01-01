import {
  AppstoreOutlined,
  CoffeeOutlined,
  CompassOutlined,
  GlobalOutlined,
  HeartOutlined,
  HomeOutlined,
  MobileOutlined,
  SkinOutlined,
} from "@ant-design/icons";
import type { ProductCategoryKey } from "../presentation";

export default function ProductIcon({ categoryKey }: { categoryKey: ProductCategoryKey }) {
  switch (categoryKey) {
    case "home_storage": return <HomeOutlined />;
    case "kitchen": return <CoffeeOutlined />;
    case "outdoor": return <CompassOutlined />;
    case "pet": return <HeartOutlined />;
    case "electronics": return <MobileOutlined />;
    case "beauty": return <SkinOutlined />;
    case "travel": return <GlobalOutlined />;
    default: return <AppstoreOutlined />;
  }
}
