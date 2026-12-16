import { createContext, useContext } from 'react'
import type { Me } from '@/lib/authApi'

export const MeContext = createContext<Me | null>(null)
/** The signed-in person and what they may do; only available inside the signed-in app. */
export const useMe = () => useContext(MeContext)!
