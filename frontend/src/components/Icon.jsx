import {
  CreditCard,
  PiggyBank,
  Landmark,
  Target,
  ArrowLeftRight,
  Sparkles,
  Smartphone,
  Home,
  Package,
  User,
  MessageCircle,
  Wallet,
  Banknote,
  Send,
  ShieldCheck,
  Headset,
  Boxes,
  Building2,
  Globe,
  CircleDollarSign,
  Plane,
  Coins,
  CheckCircle2,
  Clock,
  Archive,
  History,
} from 'lucide-react'

const icons = {
  CreditCard,
  PiggyBank,
  Landmark,
  Target,
  ArrowLeftRight,
  Sparkles,
  Smartphone,
  Home,
  Package,
  User,
  MessageCircle,
  Wallet,
  Banknote,
  Send,
  ShieldCheck,
  Headset,
  Boxes,
  Building2,
  Globe,
  CircleDollarSign,
  Plane,
  Coins,
  History,
}

export function Icon({ name, size = 20, ...rest }) {
  const Component = icons[name] || Wallet
  return <Component size={size} {...rest} />
}

export function StatusIcon({ status, size = 16 }) {
  if (status === 'active') return <CheckCircle2 size={size} />
  if (status === 'review') return <Clock size={size} />
  return <Archive size={size} />
}
