import { defineEventHandler } from 'h3'
import { servePublicMedia } from '../../utils/publicMedia'

export default defineEventHandler(servePublicMedia)
