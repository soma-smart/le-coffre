<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { normalizeExternalHttpUrl } from '@/utils/safeUrl'
import { countLines, downloadSecretAsFile, isMultiline } from '@/utils/secretFile'
import BlankLayout from '../layouts/BlankLayout.vue'
import { useContainer } from '@/plugins/container'
import { readTokenFromFragment, type RevealedSecret } from '@/domain/oneTimeLink/OneTimeLink'
import { OneTimeLinkDomainError } from '@/domain/oneTimeLink/errors'

const { oneTimeLinks } = useContainer()
const { t } = useI18n()

type CopyableField = 'login' | 'password' | 'url'

const token = ref('')
const secret = ref<RevealedSecret | null>(null)
const error = ref<string | null>(null)
const loading = ref(false)
// Which field was just copied, so only that button shows the confirmation.
const copiedField = ref<CopyableField | null>(null)
// Masked by default, like everywhere else a secret is displayed in the app:
// the recipient often opens this link with someone looking over their shoulder.
const passwordVisible = ref(false)

// The URL comes from whatever an owner typed into the vault, so it is untrusted
// input rendered on an anonymous page. Only http(s) targets get an actual link:
// without this, a stored `javascript:` URL would execute on click.
const safeUrl = computed(() => normalizeExternalHttpUrl(secret.value?.url))

// A key, a certificate or a VPN profile rather than a password: shown with its
// line breaks, and better saved as a file than copied.
const passwordIsMultiline = computed(() => isMultiline(secret.value?.password))
const passwordLineCount = computed(() => countLines(secret.value?.password ?? ''))
// Set once the file was handed to the browser, so the button confirms it.
const downloaded = ref(false)

onMounted(() => {
  // The token lives in the fragment, which the browser never sends to the
  // server. Reading it here rather than from a path or query parameter keeps it
  // out of access logs and out of the Referer of any page visited afterwards.
  token.value = readTokenFromFragment(window.location.hash)
  if (!token.value) {
    error.value = t('pages.oneTimeLink.errors.incompleteLink')
  }
})

async function reveal() {
  if (!token.value || loading.value) return
  loading.value = true
  error.value = null
  try {
    secret.value = await oneTimeLinks.consume.execute(token.value)
    // Drop the token from the address bar as soon as it is spent, so a shoulder
    // surfer or a shared screenshot does not carry it away. The current state
    // is kept: vue-router stores its own entry there, and a null would erase
    // it, so the back button afterwards would be confused about where it is.
    window.history.replaceState(window.history.state, '', window.location.pathname)
  } catch (err) {
    // A domain error's message is a fixed, deliberately generic wording
    // chosen upstream (or, for some subclasses, the backend's own detail) —
    // not ours to translate. Only our own fallback text is.
    error.value =
      err instanceof OneTimeLinkDomainError ? err.message : t('pages.oneTimeLink.errors.openFailed')
  } finally {
    loading.value = false
  }
}

function valueOf(field: CopyableField): string | null | undefined {
  if (field === 'password') return secret.value?.password
  if (field === 'login') return secret.value?.login
  return secret.value?.url
}

async function copyField(field: CopyableField) {
  const value = valueOf(field)
  if (!value) return
  await navigator.clipboard.writeText(value)
  copiedField.value = field
  setTimeout(() => (copiedField.value = null), 2000)
}

// The link is spent by now, so the file is the recipient's only other way to
// keep the value: it is built from the secret already on the page, with no
// further request.
function downloadPassword() {
  if (!secret.value?.password) return
  downloadSecretAsFile(secret.value.name, secret.value.password)
  downloaded.value = true
  setTimeout(() => (downloaded.value = false), 2000)
}
</script>

<template>
  <BlankLayout>
    <div class="flex justify-center items-center min-h-[calc(100vh-12rem)]">
      <Card class="w-full max-w-xl">
        <template #header>
          <!-- Logo beside the title rather than above it, matching MainLayout. -->
          <div class="flex gap-3 justify-center items-center pt-8 mb-4">
            <img src="/img/le-coffre.png" alt="Le Coffre" class="w-auto h-10" />
            <h1 class="text-3xl font-bold text-primary">Le Coffre</h1>
          </div>
          <h2 class="mb-4 text-2xl font-bold text-center">{{ t('pages.oneTimeLink.title') }}</h2>
        </template>

        <template #content>
          <Message v-if="error" severity="error" :closable="false" class="mb-4">
            {{ error }}
          </Message>

          <div v-if="!secret && !error">
            <Message severity="warn" :closable="false" class="mb-4">
              {{ t('pages.oneTimeLink.onceWarning') }}
            </Message>
            <Button
              :label="t('pages.oneTimeLink.revealButton')"
              icon="pi pi-eye"
              class="w-full"
              :loading="loading"
              data-testid="reveal-button"
              @click="reveal"
            />
          </div>

          <div v-if="secret" class="flex flex-col gap-3" data-testid="revealed-secret">
            <Message severity="info" :closable="false">
              {{ t('pages.oneTimeLink.usedInfo') }}
            </Message>

            <div>
              <div class="text-sm text-muted-color">{{ t('pages.oneTimeLink.name') }}</div>
              <div class="font-medium">{{ secret.name }}</div>
            </div>

            <div v-if="secret.login">
              <div class="text-sm text-muted-color">{{ t('pages.oneTimeLink.login') }}</div>
              <div class="flex gap-2 items-stretch">
                <code
                  class="grow p-2 rounded border border-surface break-all"
                  style="background-color: var(--p-content-background)"
                  data-testid="login-value"
                  >{{ secret.login }}</code
                >
                <Button
                  :icon="copiedField === 'login' ? 'pi pi-check' : 'pi pi-copy'"
                  severity="secondary"
                  class="shrink-0"
                  :aria-label="
                    copiedField === 'login'
                      ? t('pages.oneTimeLink.copied')
                      : t('pages.oneTimeLink.copyLogin')
                  "
                  data-testid="copy-login"
                  @click="copyField('login')"
                />
              </div>
            </div>

            <div v-if="secret.url">
              <div class="text-sm text-muted-color">{{ t('pages.oneTimeLink.url') }}</div>
              <div class="flex gap-2 items-stretch">
                <code
                  class="grow p-2 rounded border border-surface break-all"
                  style="background-color: var(--p-content-background)"
                  data-testid="url-value"
                  >{{ secret.url }}</code
                >
                <!-- An anchor rather than a click handler: the browser's own
                     noopener/noreferrer handling is what stops the opened page
                     from reaching back through window.opener, and keeps the
                     vault's hostname out of the third party's Referer. -->
                <a
                  v-if="safeUrl"
                  :href="safeUrl"
                  target="_blank"
                  rel="noopener noreferrer"
                  data-testid="open-url"
                >
                  <Button
                    icon="pi pi-external-link"
                    severity="secondary"
                    class="shrink-0 h-full"
                    :aria-label="t('pages.oneTimeLink.openInNewTab')"
                  />
                </a>
                <Button
                  v-else
                  icon="pi pi-exclamation-triangle"
                  severity="secondary"
                  class="shrink-0"
                  disabled
                  :aria-label="t('pages.oneTimeLink.unsafeUrlAria')"
                  v-tooltip.top="t('pages.oneTimeLink.unsafeUrlTooltip')"
                  data-testid="unsafe-url"
                />
                <Button
                  :icon="copiedField === 'url' ? 'pi pi-check' : 'pi pi-copy'"
                  severity="secondary"
                  class="shrink-0"
                  :aria-label="
                    copiedField === 'url'
                      ? t('pages.oneTimeLink.copied')
                      : t('pages.oneTimeLink.copyUrl')
                  "
                  data-testid="copy-url"
                  @click="copyField('url')"
                />
              </div>
            </div>

            <div>
              <div class="text-sm text-muted-color">{{ t('pages.oneTimeLink.password') }}</div>
              <div class="flex gap-2 items-stretch">
                <pre
                  v-if="passwordVisible && passwordIsMultiline"
                  class="grow min-w-0 p-2 text-xs font-mono rounded border border-surface overflow-auto max-h-64 whitespace-pre"
                  style="background-color: var(--p-content-background)"
                  data-testid="password-value"
                  >{{ secret.password }}</pre>
                <code
                  v-else
                  class="grow p-2 rounded border border-surface break-all"
                  style="background-color: var(--p-content-background)"
                  data-testid="password-value"
                  >{{ passwordVisible ? secret.password : '••••••••' }}</code
                >
                <Button
                  :icon="passwordVisible ? 'pi pi-eye-slash' : 'pi pi-eye'"
                  severity="secondary"
                  class="shrink-0"
                  :aria-label="
                    passwordVisible
                      ? t('pages.oneTimeLink.hidePassword')
                      : t('pages.oneTimeLink.showPassword')
                  "
                  data-testid="toggle-password"
                  @click="passwordVisible = !passwordVisible"
                />
                <Button
                  :icon="copiedField === 'password' ? 'pi pi-check' : 'pi pi-copy'"
                  severity="secondary"
                  class="shrink-0"
                  :aria-label="
                    copiedField === 'password'
                      ? t('pages.oneTimeLink.copied')
                      : t('pages.oneTimeLink.copyPassword')
                  "
                  data-testid="copy-password"
                  @click="copyField('password')"
                />
                <Button
                  :icon="downloaded ? 'pi pi-check' : 'pi pi-download'"
                  severity="secondary"
                  class="shrink-0"
                  :aria-label="
                    downloaded
                      ? t('pages.oneTimeLink.downloaded')
                      : t('pages.oneTimeLink.downloadPassword')
                  "
                  v-tooltip.top="t('pages.oneTimeLink.downloadPassword')"
                  data-testid="download-password"
                  @click="downloadPassword"
                />
              </div>
              <small
                v-if="passwordIsMultiline"
                class="text-muted-color"
                data-testid="password-multiline-hint"
                >{{ t('pages.oneTimeLink.multilineValue', { count: passwordLineCount }) }}</small
              >
            </div>
          </div>
        </template>
      </Card>
    </div>
  </BlankLayout>
</template>
